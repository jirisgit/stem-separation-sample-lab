"""Local web app. Listens on 127.0.0.1 only."""
import json
import queue
import re
import shutil
import threading
import time
import uuid
import webbrowser
from pathlib import Path

import numpy as np
import soundfile as sf
from flask import Flask, abort, jsonify, request, send_file
from werkzeug.exceptions import HTTPException

from . import media, separate as sep
from .instruments import CONTAINS, FAMILIES, STEMS, label

LIBRARY = Path(__file__).resolve().parent.parent / "library"
PEAKS = 1000
app = Flask(__name__, static_folder=None)
app.json.sort_keys = False  # levels are ordered loudest first
jobs: queue.Queue = queue.Queue()
status: dict[str, dict] = {}      # project id -> current job, in memory only
_cancels: dict[str, threading.Event] = {}
_state_lock = threading.RLock()


# ---------- projects on disk ----------

def folder(pid) -> Path:
    if not re.fullmatch(r"[0-9a-f]{12}", pid) or not (LIBRARY / pid / "project.json").is_file():
        abort(404, "Project not found.")
    return LIBRARY / pid


def read(pid) -> dict:
    with _state_lock:
        return json.loads((LIBRARY / pid / "project.json").read_text("utf-8"))


def update(pid, **changes) -> dict:
    with _state_lock:
        path = LIBRARY / pid / "project.json"
        data = (json.loads(path.read_text("utf-8")) if path.exists() else {}) | changes
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1), "utf-8")
        tmp.replace(path)
        return data


def track_path(pid, name) -> Path:
    if name == "mix":
        return folder(pid) / "mix.wav"
    if name not in STEMS and name != sep.REST:
        abort(404, "Track not found.")
    path = folder(pid) / "stems" / f"{name}.wav"
    if not path.is_file():
        abort(404, "Track not found.")
    return path


def peaks(path) -> list[float]:
    with sf.SoundFile(path) as f:
        size = max(1, -(-f.frames // PEAKS))
        return [round(float(np.abs(b).max()), 3)
                for b in f.blocks(size, dtype="float32", always_2d=True)]


def public(p) -> dict:
    return {k: v for k, v in p.items() if k != "source"} | {"job": status.get(p["id"])}


# ---------- background work, one job at a time ----------

def enqueue(pid, kind, fn):
    with _state_lock:
        if pid in status and status[pid]["state"] in ("queued", "running"):
            abort(409, "This file is already being processed.")
        status[pid] = {"kind": kind, "state": "queued", "progress": 0, "eta": None, "error": None}
    _cancels[pid] = threading.Event()
    jobs.put((pid, fn, _cancels[pid]))


def worker():
    while True:
        pid, fn, cancel = jobs.get()
        job = status.get(pid)
        if job is None:
            continue

        def progress(frac, eta):
            job.update(progress=frac, eta=eta)
        try:
            if cancel.is_set():
                raise sep.Cancelled
            job["state"] = "running"
            fn(progress, cancel.is_set)
            job["state"] = "done"
        except sep.Cancelled:
            job["state"] = "cancelled"
        except Exception as e:  # shown in the UI; the worker must survive
            if not isinstance(e, media.MediaError):
                app.logger.exception("Job failed")
            job.update(state="error", error=str(e) or type(e).__name__)


def import_job(pid, start, end):
    def run(progress, cancelled):
        p, d = read(pid), LIBRARY / pid
        info = media.probe(d / p["source"])
        media.extract_audio(d / p["source"], d / "mix.wav", start, end)
        frames = sf.info(d / "mix.wav").frames
        if not frames:
            raise media.MediaError("There is no audio in the chosen time range.")
        update(pid, ready=True, video=info["video"], duration=frames / sep.SR,
               start=start, end=end, tracks={"mix": peaks(d / "mix.wav")})
        status[pid]["kind"] = "detect"
        levels = sep.detect(d / "mix.wav", progress, cancelled)
        update(pid, levels=levels)
    return run


def split_job(pid, stems, quality):
    def run(progress, cancelled):
        d = LIBRARY / pid
        sep.separate(d / "mix.wav", d / "stems", stems, quality,
                     lambda f, eta: progress(f * 0.98, eta), cancelled)
        tracks = read(pid)["tracks"]
        have = [s for s in STEMS if s in tracks or s in stems]
        sep.write_rest(d / "mix.wav", d / "stems", have)
        tracks |= {s: peaks(d / "stems" / f"{s}.wav") for s in [*stems, sep.REST]}
        update(pid, tracks=tracks)
    return run


# ---------- routes ----------

@app.before_request
def only_this_page():
    """Other websites must not be able to drive the app through the browser."""
    host = request.host.rsplit(":", 1)[0]
    if host not in ("127.0.0.1", "localhost"):
        abort(403)
    origin = request.headers.get("Origin")
    if request.method not in ("GET", "HEAD") and origin != f"http://{request.host}":
        abort(403)


@app.errorhandler(HTTPException)
def http_error(e):
    return jsonify(error=e.description), e.code


@app.errorhandler(media.MediaError)
def media_error(e):
    return jsonify(error=str(e)), 422


@app.get("/")
def index():
    return send_file(Path(__file__).parent / "web" / "index.html", max_age=0)


@app.get("/api/instruments")
def instruments():
    return jsonify(
        families=[{"name": f, "stems": [{"id": s, "label": label(s), "group": s in CONTAINS}
                                        for s in stems]} for f, stems in FAMILIES])


@app.get("/api/projects")
def projects():
    found = [read(p.parent.name) for p in LIBRARY.glob("*/project.json")]
    found.sort(key=lambda p: -p["created"])
    return jsonify([public(p) | {"tracks": list(p.get("tracks", {}))} for p in found])


@app.post("/api/projects")
def create():
    """The request body is the raw file, streamed to disk."""
    name = Path(request.args.get("name", "").replace("\\", "/")).name or "file"
    try:
        start = float(request.args.get("start") or 0) or None
        end = float(request.args.get("end") or 0) or None
    except ValueError:
        abort(400, "Start and end must be numbers.")
    if end and end <= (start or 0):
        abort(400, "The end must be after the start.")
    pid = uuid.uuid4().hex[:12]
    d = LIBRARY / pid
    d.mkdir(parents=True)
    suffix = re.sub(r"[^.\w]", "", Path(name).suffix)[:10]
    try:
        with open(d / f"source{suffix}", "wb") as f:
            shutil.copyfileobj(request.stream, f, 1 << 20)
        if not media.probe(d / f"source{suffix}")["audio"]:
            raise media.MediaError("This file has no audio track.")
    except media.MediaError:
        shutil.rmtree(d, ignore_errors=True)
        abort(422, "This file could not be read as video or audio, or it has no sound.")
    except Exception:
        shutil.rmtree(d, ignore_errors=True)
        raise
    p = update(pid, id=pid, name=name, source=f"source{suffix}", created=time.time(),
               ready=False, tracks={})
    enqueue(pid, "import", import_job(pid, start, end))
    return jsonify(public(p)), 201


@app.get("/api/projects/<pid>")
def project(pid):
    folder(pid)
    return jsonify(public(read(pid)))


@app.delete("/api/projects/<pid>")
def delete(pid):
    d = folder(pid)
    if status.get(pid, {}).get("state") in ("queued", "running"):
        abort(409, "Stop the current job first.")
    shutil.rmtree(d)
    status.pop(pid, None)
    return "", 204


@app.post("/api/projects/<pid>/split")
def split(pid):
    folder(pid)
    body = request.get_json()
    stems = [s for s in STEMS if s in body.get("stems", [])]
    if not stems or not read(pid).get("ready"):
        abort(400, "Choose at least one instrument.")
    quality = body.get("quality", "fast")
    if quality not in sep.OVERLAP:
        abort(400, "Unknown quality.")
    enqueue(pid, "split", split_job(pid, stems, quality))
    return "", 202


@app.post("/api/projects/<pid>/cancel")
def cancel(pid):
    folder(pid)
    if pid in _cancels:
        _cancels[pid].set()
    return "", 202


@app.get("/api/projects/<pid>/pcm/<name>")
def pcm(pid, name):
    """Raw 16-bit stereo samples, so the page can schedule tracks sample-accurately."""
    start, count = request.args.get("from", 0, int), request.args.get("count", 0, int)
    with sf.SoundFile(track_path(pid, name)) as f:
        f.seek(min(max(start, 0), f.frames))
        data = f.read(min(max(count, 0), sep.SR * 30), dtype="int16", always_2d=True)
    return data.tobytes(), {"Content-Type": "application/octet-stream", "Cache-Control": "no-store"}


@app.get("/api/projects/<pid>/video")
def video(pid):
    d, p = folder(pid), read(pid)
    if request.args.get("compatible"):
        if not (d / "preview.mp4").exists():
            media.make_preview(d / p["source"], d / "preview.tmp.mp4")
            (d / "preview.tmp.mp4").replace(d / "preview.mp4")
        return send_file(d / "preview.mp4", conditional=True)
    return send_file(d / p["source"], conditional=True)


@app.get("/api/projects/<pid>/download/<name>")
def download(pid, name):
    title = {"mix": "original", "rest": "everything else"}.get(name) or label(name)
    return send_file(track_path(pid, name), as_attachment=True,
                     download_name=f"{Path(read(pid)['name']).stem} - {title}.wav")


@app.post("/api/projects/<pid>/export")
def export(pid):
    """Render the current mixer settings to a WAV or a video."""
    d, p, body = folder(pid), read(pid), request.get_json()
    sources = [(track_path(pid, n), min(max(float(g), 0), 2))
               for n, g in body.get("gains", {}).items() if float(g) > 0]
    if not sources:
        abort(400, "Every track is muted.")
    out = d / "exports"
    out.mkdir(exist_ok=True)
    stem = f"{Path(p['name']).stem} - mix {time.strftime('%H%M%S')}"
    wav = out / f"{stem}.wav"
    sep.mixdown(sources, wav)
    final = wav
    if body.get("video") and p.get("video"):
        final = out / f"{stem}.mp4"
        try:
            media.replace_audio(d / p["source"], wav, final, p.get("start"), p.get("end"))
        finally:
            wav.unlink()
    return jsonify(url=f"/api/projects/{pid}/exports/{final.name}", name=final.name)


@app.get("/api/projects/<pid>/exports/<name>")
def exported(pid, name):
    path = folder(pid) / "exports" / Path(name).name
    if not path.is_file():
        abort(404)
    return send_file(path, as_attachment=True)


def run(port, open_browser=True):
    if not sep.net.MODEL_FILE.exists():
        raise SystemExit(f"Model file is missing: {sep.net.MODEL_FILE}\nRun setup.ps1 to download it.")
    LIBRARY.mkdir(exist_ok=True)
    threading.Thread(target=worker, daemon=True).start()
    url = f"http://127.0.0.1:{port}"
    print(f"Stem splitter is running at {url}  (Ctrl+C to stop)")
    if open_browser:
        threading.Timer(1, webbrowser.open, [url]).start()
    import logging
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    app.run("127.0.0.1", port, threaded=True)
