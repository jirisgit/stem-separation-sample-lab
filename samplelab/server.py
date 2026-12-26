"""Local web app. Listens on 127.0.0.1 only."""
import logging
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import uuid
import webbrowser
from pathlib import Path

import numpy as np
import soundfile as sf
from flask import Flask, abort, jsonify, request, send_file, send_from_directory
from werkzeug.exceptions import HTTPException

from stemsplit import media
from stemsplit import separate as sep
from stemsplit.instruments import CONTAINS, FAMILIES, STEMS, label

from . import clean, library, names, store
from .store import DATA, Problem

app = Flask(__name__, static_folder=None)
app.json.sort_keys = False
jobs: dict[str, dict] = {}                  # stem separations and video previews
_cancel: dict[str, threading.Event] = {}
_heavy: queue.Queue = queue.Queue()
_wake = threading.Event()
_focus = None                               # this source is prepared first
RENDERS = DATA / "renders"
LONGEST_CLEAN = 600


# ---------- background work ----------

def prepare_loop():
    while True:
        with store.lock:
            todo = [s for s in store.sources.values() if s["state"] == "queued"]
            todo.sort(key=lambda s: s["id"] != _focus)
            if todo:
                todo[0]["state"] = "working"
        if not todo:
            _wake.wait(2)
            _wake.clear()
            continue
        s = todo[0]
        try:
            store.prepare(s)
        except (Problem, media.MediaError) as e:
            s.update(state="error", error=str(e))
        except Exception as e:                # one broken file must not stop the rest
            app.logger.exception("Preparing failed")
            s.update(state="error", error=str(e) or type(e).__name__)
        store.persist()


def heavy_loop():
    while True:
        jid, fn = _heavy.get()
        job, stop = jobs[jid], _cancel[jid]
        try:
            if stop.is_set():
                raise sep.Cancelled
            job["state"] = "running"
            fn(lambda f, eta=None: job.update(progress=f, eta=eta), stop.is_set)
            job.update(state="done", progress=1)
        except sep.Cancelled:
            job["state"] = "cancelled"
        except Exception as e:
            if not isinstance(e, (Problem, media.MediaError)):
                app.logger.exception("Job failed")
            job.update(state="error", error=str(e) or type(e).__name__)


def enqueue(kind, sid, title, fn):
    jid = uuid.uuid4().hex[:8]
    jobs[jid] = {"id": jid, "kind": kind, "source": sid, "title": title, "state": "queued",
                 "progress": 0, "eta": None, "error": None}
    _cancel[jid] = threading.Event()
    _heavy.put((jid, fn))
    return jid


# ---------- helpers ----------

def source(sid):
    if sid not in store.sources:
        abort(404, "source not found")
    return store.sources[sid]


def ready(sid):
    s = source(sid)
    if not s.get("frames"):
        abort(409, "this file is not ready yet")
    if not store.audio_path(s).exists():
        abort(410, "the original file was moved or deleted")
    return s


def audio(ref):
    """'s:<source>', 'r:<render>' or 'l:<path in the sample folder>' -> (file, stored peaks)"""
    kind, _, key = (ref or "").partition(":")
    if kind == "s":
        s = ready(key)
        return store.audio_path(s), store.folder(key) / "peaks.npy"
    if kind == "r" and re.fullmatch(r"[0-9a-f]{12}", key) and (RENDERS / f"{key}.wav").exists():
        return RENDERS / f"{key}.wav", None
    if kind == "l":
        return library.resolve(key), None
    abort(404, "audio not found")


def span(b, s):
    try:
        a = max(0.0, float(b.get("start") or 0))
        z = min(s["duration"], float(b["end"]) if b.get("end") is not None else s["duration"])
    except (TypeError, ValueError):
        abort(400, "start and end must be numbers")
    if z - a < 0.005:
        abort(400, "the selection is empty")
    return a, z


def cut(b):
    """The cleaned selection as (samples, rate, source, start, end)."""
    s = ready(b.get("id"))
    a, z = span(b, s)
    opts = b.get("clean") or {}
    if z - a > LONGEST_CLEAN and any(opts.get(k) for k in ("highpass", "hum", "denoise")):
        abort(400, f"clean-up works on selections up to {LONGEST_CLEAN // 60} minutes")
    if z - a > 3 * 3600:
        abort(400, "the selection is longer than 3 hours")
    path = store.audio_path(s)
    x, sr = store.read(path, a, z)
    noise = None
    if opts.get("denoise"):
        n = b.get("noise")
        if not n:
            q = store.analysis(s["id"]).get("quiet")
            n = [q, q + 1] if q is not None else [a, z]
        noise, _ = store.read(path, float(n[0]), min(float(n[1]), float(n[0]) + 20))
    return clean.apply(x, sr, opts, noise), sr, s, a, z


def body():
    b = request.get_json(silent=True)
    if not isinstance(b, dict):
        abort(400, "bad request")
    return b


@app.before_request
def only_this_page():
    """Other websites must not be able to drive the app through the browser."""
    if request.host.rsplit(":", 1)[0] not in ("127.0.0.1", "localhost"):
        abort(403)
    if request.method not in ("GET", "HEAD") and request.headers.get("Origin") != f"http://{request.host}":
        abort(403)


@app.errorhandler(HTTPException)
def http_error(e):
    return jsonify(error=e.description), e.code


@app.errorhandler(Problem)
@app.errorhandler(media.MediaError)
@app.errorhandler(sf.LibsndfileError)
def problem(e):
    return jsonify(error=str(e)), 422


@app.errorhandler(OSError)
def os_error(e):
    return jsonify(error=e.strerror or str(e)), 422


# ---------- page ----------

@app.get("/")
@app.get("/<path:name>")
def page(name="index.html"):
    return send_from_directory(Path(__file__).parent / "web", name, max_age=0)


@app.get("/api/state")
def state():
    global _focus
    _focus = request.args.get("open") or _focus
    with store.lock:
        items = [{k: v for k, v in s.items() if k != "direct"} for s in store.sources.values()]
    live = [j for j in jobs.values() if j["state"] in ("queued", "running", "error")]
    return jsonify(sources=items, jobs=live, settings=store.settings())


@app.get("/api/instruments")
def instruments():
    return jsonify(available=sep.net.MODEL_FILE.exists(),
                   families=[{"name": f, "stems": [{"id": s, "label": label(s), "group": s in CONTAINS}
                                                   for s in stems]} for f, stems in FAMILIES])


# ---------- sources ----------

def register(paths, **extra):
    added = 0
    for p in store.find_media(paths):
        added += store.add(p, **extra)[1]
    store.persist()
    _wake.set()
    return added


@app.post("/api/sources")
def add_sources():
    paths = [str(p).strip().strip('"') for p in body().get("paths", []) if str(p).strip().strip('"')]
    return jsonify(added=register(paths))


@app.post("/api/pick")
def pick():
    """Native Windows dialog; the browser itself never reveals where a file lives."""
    kind = body().get("kind")
    if kind not in ("files", "folder", "library"):
        abort(400)
    p = subprocess.run([sys.executable, "-m", "samplelab.pick", kind], capture_output=True, text=True,
                       encoding="utf-8", cwd=store.ROOT, env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if p.returncode:
        raise Problem("the file dialog could not be opened. paste a path instead")
    paths = [x for x in p.stdout.splitlines() if x]
    if kind == "library":
        return jsonify(path=paths[0] if paths else None)
    return jsonify(added=register(paths), picked=len(paths))


@app.post("/api/upload")
def upload():
    """Dropped files are copied to samplelab_data/imports; the body is the raw file."""
    name = Path(request.args.get("name", "").replace("\\", "/")).name
    if Path(name).suffix.lower() not in store.AUDIO | store.VIDEO:
        raise Problem(f"not an audio or video file: {name}")
    d = DATA / "imports"
    d.mkdir(parents=True, exist_ok=True)
    stem, suffix = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", Path(name).stem)[:120], Path(name).suffix
    p, n = d / f"{stem}{suffix}", 2
    while p.exists():
        p, n = d / f"{stem}_{n}{suffix}", n + 1
    tmp = d / f".{uuid.uuid4().hex}.part"
    try:
        with open(tmp, "wb") as f:
            shutil.copyfileobj(request.stream, f, 1 << 20)
        tmp.rename(p)
    finally:
        tmp.unlink(missing_ok=True)
    return jsonify(added=register([p]))


@app.get("/api/sources/<sid>")
def source_details(sid):
    return jsonify(source(sid) | {"analysis": store.analysis(sid)})


@app.delete("/api/sources/<sid>")
def remove_source(sid):
    source(sid)
    family = {sid} | {s["id"] for s in store.sources.values() if s["parent"] == sid}
    if any(store.sources[i]["state"] in ("working", "analysing") for i in family) or any(
            j["source"] in family and j["state"] in ("queued", "running") for j in jobs.values()):
        abort(409, "this file is still being processed")
    store.remove(sid)
    return "", 204


@app.get("/api/sources/<sid>/thumb")
def thumb(sid):
    source(sid)
    return send_from_directory(store.folder(sid), "thumb.jpg", max_age=86400)


@app.get("/api/sources/<sid>/video")
def video(sid):
    s = source(sid)
    small = store.folder(sid) / "preview.mp4"
    return send_file(small if request.args.get("compatible") and small.exists() else s["path"], conditional=True)


@app.post("/api/sources/<sid>/preview")
def make_preview(sid):
    """For video formats the browser cannot play (HEVC from phones, avi ...)."""
    s = source(sid)
    if s["preview"]:
        return "", 202
    s["preview"] = "working"

    def run():
        tmp = store.folder(sid) / "preview.tmp.mp4"
        try:
            media._run(["ffmpeg", "-y", "-v", "error", "-i", s["path"], "-map", "0:v:0", "-an", "-vf",
                        "scale=-2:'min(360,ih)',fps=25", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28",
                        "-g", "25", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(tmp)])
            tmp.replace(store.folder(sid) / "preview.mp4")
            s["preview"] = "ready"
        except (media.MediaError, OSError):
            s["preview"] = "failed"
    threading.Thread(target=run, daemon=True).start()
    return "", 202


# ---------- audio for the page ----------

@app.get("/api/info")
def info():
    path, _ = audio(request.args.get("ref"))
    i = sf.info(path)
    return jsonify(sr=i.samplerate, channels=i.channels, frames=i.frames, duration=i.duration)


@app.get("/api/peaks")
def peaks():
    path, cached = audio(request.args.get("ref"))
    a, z = request.args.get("from", 0, float), request.args.get("to", 0, float)
    px = min(max(request.args.get("px", 1000, int), 1), 8000)
    if not a < z:
        abort(400)
    if cached is None and z - a > 900:
        abort(400, "too long")
    return store.peaks(path, cached, a, z, px).astype("<i2").tobytes(), {
        "Content-Type": "application/octet-stream", "Cache-Control": "no-store"}


@app.get("/api/pcm")
def pcm():
    """Raw 16-bit samples, so the page can loop and switch sample-accurately."""
    path, _ = audio(request.args.get("ref"))
    a, n = request.args.get("from", 0, int), request.args.get("count", 0, int)
    with sf.SoundFile(path) as f:
        f.seek(min(max(a, 0), f.frames))
        data = f.read(min(max(n, 0), f.samplerate * 30), dtype="int16", always_2d=True)
    return data.astype("<i2").tobytes(), {"Content-Type": "application/octet-stream", "Cache-Control": "no-store"}


# ---------- selection: analyse, clean, save, separate ----------

@app.post("/api/analyze")
def analyze():
    b = body()
    path, _ = audio(b.get("ref"))
    return jsonify(store.analyze_range(path, *span(b, {"duration": sf.info(path).duration})))


@app.post("/api/render")
def render():
    x, sr, *_ = cut(body())
    RENDERS.mkdir(parents=True, exist_ok=True)
    old = sorted(RENDERS.glob("*.wav"), key=lambda p: p.stat().st_mtime)
    for p in old[:-8]:
        try:
            p.unlink()
        except OSError:
            pass
    rid = uuid.uuid4().hex[:12]
    sf.write(RENDERS / f"{rid}.wav", np.clip(x, -1, 1), sr, "PCM_24")
    return jsonify(ref=f"r:{rid}", duration=len(x) / sr, peak=float(np.abs(x).max(initial=0)))


@app.post("/api/name")
def name():
    b = body()
    number = b.get("number") or library.next_number(library.clean_folder(b.get("folder")))
    return jsonify(name=names.build(b.get("parts") or {}, b.get("use") or {}, int(number)) + ".wav")


@app.post("/api/save")
def save():
    b = body()
    bits, rate = b.get("bits", 24), b.get("rate")
    if bits not in (16, 24) or rate not in (None, 44100, 48000):
        abort(400, "unknown format")
    x, sr, s, a, z = cut(b)
    if not len(x):
        abort(400, "nothing left after trimming")
    if rate:
        x, sr = store.resample(x, sr, rate), rate
    parts = b.get("parts") or {}
    facts = {k: parts.get(k) for k in ("bpm", "pitch", "octave", "root", "scale", "type")}
    path = library.save(x, sr, bits, b.get("folder"), parts, b.get("use") or {},
                        facts | {"source": s["name"], "start": round(a, 4), "end": round(z, 4)})
    return jsonify(path=path)


@app.post("/api/stems")
def stems():
    b = body()
    s = ready(b.get("id"))
    a, z = span(b, s)
    want = [x for x in STEMS if x in (b.get("stems") or [])]
    if not want:
        abort(400, "choose at least one instrument")
    if b.get("quality", "fast") not in sep.OVERLAP:
        abort(400)
    if not sep.net.MODEL_FILE.exists():
        raise Problem("the separation model is missing. run setup.ps1")
    clock = f"{int(a // 60):02d}m{int(a % 60):02d}s"

    def run(progress, cancelled):
        out = store.folder(s["id"]) / "stems" / uuid.uuid4().hex[:8]
        out.mkdir(parents=True)
        try:
            mix = out / "mix.wav"
            media._run(["ffmpeg", "-y", "-v", "error", "-ss", str(a), "-i", str(store.audio_path(s)), "-t",
                        str(z - a), "-ac", "2", "-ar", str(sep.SR), "-c:a", "pcm_s24le", str(mix)])
            sep.separate(mix, out, want, b.get("quality", "fast"), lambda f, e: progress(f * .98, e), cancelled)
            sep.write_rest(mix, out, want)
            mix.unlink()
        except BaseException:
            shutil.rmtree(out, ignore_errors=True)
            raise
        base = Path(s["name"]).stem
        for x in [*want, sep.REST]:
            p = out / f"{x}.wav"
            store.add(p, parent=s["id"], variant=x, offset=a,
                      name=f"{base} {clock} {'everything else' if x == sep.REST else label(x).lower()}",
                      original=s.get("original") or base)
        store.persist()
        _wake.set()
    return jsonify(job=enqueue("stems", s["id"], f"{s['name']} {clock}", run)), 202


@app.post("/api/jobs/<jid>/cancel")
def cancel(jid):
    if jid in _cancel:
        _cancel[jid].set()
        if jobs[jid]["state"] == "error":       # dismissed
            jobs[jid]["state"] = "seen"
    return "", 202


# ---------- sample folder ----------

@app.get("/api/library")
def lib():
    return jsonify(library.listing())


@app.post("/api/library/folder")
def lib_folder():
    return jsonify(path=library.make_folder(body().get("name")))


@app.post("/api/library/move")
def lib_move():
    b = body()
    return jsonify(paths=library.move(b["paths"], b.get("folder", "")))


@app.post("/api/library/rename")
def lib_rename():
    b = body()
    return jsonify(path=library.rename(b["path"], b.get("name"), b.get("parts"), b.get("use")))


@app.post("/api/library/trash")
def lib_trash():
    library.trash(body()["paths"])
    return "", 204


@app.post("/api/library/open")
def lib_open():
    """Use a sample as a source, to cut or clean it again."""
    s, _ = store.add(library.resolve(body()["path"]))
    store.persist()
    _wake.set()
    return jsonify(id=s["id"])


@app.post("/api/settings")
def change_settings():
    b, new = body(), {}
    if b.get("library"):
        p = Path(str(b["library"]).strip().strip('"'))
        if not p.is_absolute():
            raise Problem("use a full path, for example D:\\samples")
        if len(p.parts) < 2:
            raise Problem("choose a folder, not a whole drive")
        p.mkdir(parents=True, exist_ok=True)
        new["library"] = str(p.resolve())
    if b.get("numbering") in ("library", "folder"):
        new["numbering"] = b["numbering"]
    return jsonify(store.save_settings(**new))


def run(port, open_browser=True):
    DATA.mkdir(exist_ok=True)
    store.load()
    for t in (prepare_loop, prepare_loop, heavy_loop):
        threading.Thread(target=t, daemon=True).start()
    url = f"http://127.0.0.1:{port}"
    print(f"Sample lab is running at {url}  (Ctrl+C to stop)")
    if open_browser:
        threading.Timer(1, webbrowser.open, [url]).start()
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    app.run("127.0.0.1", port, threaded=True)
