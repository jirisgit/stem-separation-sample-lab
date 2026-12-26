"""Settings and source recordings. Originals are read in place and never changed."""
import hashlib
import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

from stemsplit import media

from . import dsp

ROOT = Path(__file__).resolve().parent.parent
HOME = Path(os.environ.get("SAMPLELAB_HOME") or ROOT)      # tests use their own
DATA = HOME / "samplelab_data"
AUDIO = {".aac", ".m4a", ".mp3", ".wav", ".flac", ".ogg", ".opus", ".aif", ".aiff", ".wma", ".caf",
         ".amr", ".3ga", ".w64", ".mka"}
VIDEO = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".mts", ".m2ts", ".3gp", ".mpg", ".mpeg", ".wmv"}
BIN = 256          # samples per stored peak
lock = threading.RLock()


class Problem(Exception):
    """Something to tell the user."""


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), "utf-8")
    tmp.replace(path)


def _load(path, default):
    try:
        return json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return default


# ---------- settings ----------

def settings():
    return {"library": str(HOME / "samples"), "numbering": "library"} | _load(DATA / "settings.json", {})


def save_settings(**changes):
    with lock:
        new = settings() | changes
        _write(DATA / "settings.json", new)
        return new


# ---------- sources ----------

sources: dict[str, dict] = {}


def load():
    sources.clear()
    sources.update(_load(DATA / "sources.json", {}))
    for s in sources.values():
        if s["state"] in ("queued", "working"):
            s["state"] = "queued"
        s["preview"] = "ready" if (folder(s["id"]) / "preview.mp4").exists() else None


def persist():
    with lock:
        _write(DATA / "sources.json", sources)


def folder(sid) -> Path:
    return DATA / "cache" / sid


def get(sid) -> dict:
    if sid not in sources:
        raise KeyError(sid)
    return sources[sid]


def add(path, **extra):
    """Register one file. Returns (source, is it new)."""
    path = Path(path).resolve()
    st = path.stat()
    sid = hashlib.sha1(f"{path}|{st.st_size}|{st.st_mtime_ns}".lower().encode()).hexdigest()[:12]
    with lock:
        if sid in sources:
            return sources[sid], False
        sources[sid] = {"id": sid, "path": str(path), "name": path.name, "size": st.st_size,
                        "added": time.time(), "state": "queued", "error": None, "video": False,
                        "duration": None, "sr": None, "channels": None, "frames": None, "direct": False, "bpm": None, "key": None,
                        "parent": None, "preview": None} | extra
        return sources[sid], True


def find_media(paths):
    """Media files in a mix of files and folders (searched with subfolders)."""
    out = []
    own = (DATA / "cache").resolve()
    for p in map(Path, paths):
        if p.is_dir():
            out += sorted((f for f in p.rglob("*") if f.suffix.lower() in AUDIO | VIDEO and f.is_file()
                           and not f.name.startswith("._") and not f.resolve().is_relative_to(own)),
                          key=lambda f: str(f).lower())
        elif p.is_file():
            out.append(p)
        else:
            raise Problem(f"not found: {p}")
    return out


def remove(sid):
    """Forget a source and its derived stems. Only deletes what this app made in its cache."""
    with lock:
        for child in [s["id"] for s in sources.values() if s["parent"] == sid]:
            remove(child)
        s = sources.pop(sid)
        made = Path(s["path"])
        if s["parent"] and made.is_relative_to((DATA / "cache").resolve()):
            made.unlink(missing_ok=True)
        shutil.rmtree(folder(sid), ignore_errors=True)
        persist()


# ---------- preparing a source: decode, waveform, analysis ----------

def audio_path(s) -> Path:
    return Path(s["path"]) if s.get("direct") else folder(s["id"]) / "audio.flac"


def _direct(path):
    """PCM files are used as they are; everything else needs decoding."""
    if path.suffix.lower() not in (".wav", ".flac", ".aif", ".aiff", ".w64"):
        return False
    try:
        return sf.info(path).channels <= 2
    except sf.LibsndfileError:
        return False


def write_peaks(audio, dst):
    """Lowest and highest sample of every BIN samples, all channels together."""
    with sf.SoundFile(audio) as f:
        parts = []
        for b in f.blocks(BIN * 4096, dtype="int16", always_2d=True):
            n = -(-len(b) // BIN)
            if len(b) < n * BIN:
                b = np.concatenate([b, np.repeat(b[-1:], n * BIN - len(b), 0)])
            b = b.reshape(n, -1)
            parts.append(np.stack([b.min(1), b.max(1)], 1))
    np.save(dst, np.concatenate(parts) if parts else np.zeros((0, 2), "int16"))


def _mono_stream(path):
    """22.05 kHz mono blocks of a file of any length."""
    p = subprocess.Popen(["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:a:0", "-ac", "1", "-ar",
                          str(dsp.SR), "-f", "f32le", "-"], stdout=subprocess.PIPE,
                         stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        while data := p.stdout.read(dsp.SR * 4 * 20):
            yield np.frombuffer(data[:len(data) // 4 * 4], "float32")
    finally:
        p.stdout.close()
        p.wait()


def prepare(s):
    src, d = Path(s["path"]), folder(s["id"])
    if not src.exists():
        raise Problem("the original file was moved or deleted")
    d.mkdir(parents=True, exist_ok=True)
    info = media.probe(src)
    if not info["audio"]:
        raise Problem("no sound in this file")
    s["video"], s["direct"] = info["video"], _direct(src)
    if info["video"]:
        try:
            media._run(["ffmpeg", "-y", "-v", "error", "-ss", str(info["duration"] * 0.2), "-i", str(src),
                        "-frames:v", "1", "-vf", "scale=240:-2", str(d / "thumb.jpg")])
        except media.MediaError:
            pass
    if not s["direct"]:
        # first_pts=0: sample 0 is the start of the video, so picture and sound stay together
        out = d / "audio.part.flac"
        layout = json.loads(media._run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
                                        "stream=channels", "-of", "json", str(src)]))["streams"][0]
        media._run(["ffmpeg", "-y", "-v", "error", "-i", str(src), "-map", "0:a:0", "-vn", "-map_metadata", "-1",
                    "-af", "aresample=async=1:first_pts=0", "-ac", str(min(2, layout["channels"])),
                    "-c:a", "flac", "-compression_level", "3", "-sample_fmt", "s32", str(out)])
        out.replace(d / "audio.flac")
    audio = audio_path(s)
    i = sf.info(audio)
    if not i.frames:
        raise Problem("no sound in this file")
    write_peaks(audio, d / "peaks.npy")
    s.update(sr=i.samplerate, channels=i.channels, frames=i.frames, duration=i.frames / i.samplerate,
             state="analysing")
    a = dsp.analyze_stream(_mono_stream(audio))
    _write(d / "analysis.json", a)
    k = a["key"]
    s.update(bpm=a["bpm"], key=k["root"] and f"{k['root']} {k['scale'].replace('_', ' ')}", state="ready")


def analysis(sid):
    return _load(folder(sid) / "analysis.json", {})


# ---------- reading audio ----------

def read(path, start=0.0, end=None):
    """(float32 samples x channels, rate)"""
    with sf.SoundFile(path) as f:
        a = min(max(0, round(start * f.samplerate)), f.frames)
        b = f.frames if end is None else min(max(a, round(end * f.samplerate)), f.frames)
        f.seek(a)
        return f.read(b - a, dtype="float32", always_2d=True), f.samplerate


def resample(x, sr, to):
    if sr == to or not len(x):
        return x
    g = np.gcd(sr, to)
    return resample_poly(x, to // g, sr // g, axis=0).astype("float32")


def analyze_range(path, start=0.0, end=None, longest=180):
    info = sf.info(path)
    end = info.duration if end is None else end
    if end - start > longest:                     # the middle says enough
        mid = (start + end) / 2
        start, end = mid - longest / 2, mid + longest / 2
    x, sr = read(path, start, end)
    a = dsp.analyze(resample(x.mean(1), sr, dsp.SR))
    a["beats"] = [round(b + start, 4) for b in a["beats"]]
    return a


def peaks(audio, cached, start, end, px):
    """(min, max) int16 pairs, px of them, between two times."""
    with sf.SoundFile(audio) as f:
        sr, total = f.samplerate, f.frames
        a, b = start * sr, end * sr
        edges = np.linspace(a, b, px + 1)
        if (b - a) / px < BIN * 1.5 or cached is None:
            lo, hi = int(max(0, np.floor(a))), int(min(total, np.ceil(b) + 1))
            f.seek(min(lo, total))
            x = f.read(max(0, hi - lo), dtype="int16", always_2d=True)
            data, scale, first = np.stack([x.min(1), x.max(1)], 1) if len(x) else np.zeros((0, 2), "int16"), 1, lo
        else:
            data, scale, first = np.load(cached, mmap_mode="r"), BIN, 0
    i = np.clip(np.floor(edges / scale).astype(int) - first, 0, len(data))
    out = np.zeros((px, 2), "int16")
    used = np.flatnonzero((i[:-1] < len(data)) & (edges[1:] > 0))
    if len(used):
        lo, hi = i[used], np.maximum(i[used + 1], i[used] + 1)
        part = np.concatenate([data[lo[0]:hi[-1]], data[hi[-1] - 1:hi[-1]]])
        lo, hi = lo - lo[0], hi - lo[0]
        pairs = np.stack([lo, hi], 1).ravel()
        out[used, 0] = np.minimum.reduceat(part[:, 0], pairs)[::2]
        out[used, 1] = np.maximum.reduceat(part[:, 1], pairs)[::2]
    return out
