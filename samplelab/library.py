"""The sample folder. Facts about a sample are stored inside its WAV, so they survive moves."""
import json
import threading
from pathlib import Path

import numpy as np
import soundfile as sf
from send2trash import send2trash

from . import names
from .store import AUDIO, Problem, settings

lock = threading.RLock()
_seen: dict[str, tuple] = {}


def root() -> Path:
    p = Path(settings()["library"])
    p.mkdir(parents=True, exist_ok=True)
    return p.resolve()


def resolve(rel, exists=True) -> Path:
    """A path inside the sample folder; anything else is refused."""
    base = root()
    p = (base / str(rel or "")).resolve()
    if not p.is_relative_to(base):
        raise Problem("that is outside the sample folder")
    if exists and not p.exists():
        raise Problem(f"not found: {rel}")
    return p


def rel(p) -> str:
    return "" if p == root() else p.relative_to(root()).as_posix()


def _files():
    return [p for p in root().rglob("*") if p.is_file() and p.suffix.lower() in AUDIO]


def _facts(p):
    st = p.stat()
    stamp = (st.st_mtime_ns, st.st_size)
    if _seen.get(str(p), (None,))[0] == stamp:
        return _seen[str(p)][1]
    out = {"duration": None, "sr": None, "channels": None, "meta": None, "thumb": [], "level": None}
    try:
        with sf.SoundFile(p) as f:
            out |= {"duration": f.frames / f.samplerate, "sr": f.samplerate, "channels": f.channels}
            try:
                meta = json.loads(f.comment)
                out["meta"] = meta["samplelab"] if isinstance(meta, dict) else None
            except (ValueError, KeyError, TypeError):
                pass
            size = max(1, -(-f.frames // 80))
            if f.frames < f.samplerate * 600:
                loud = 0.0
                for b in f.blocks(size, dtype="float32", always_2d=True):
                    out["thumb"].append(round(float(np.abs(b).max()), 3))
                    loud = max(loud, float((b ** 2).mean()))
                out["level"] = round(10 * float(np.log10(loud + 1e-10)), 1)   # loudest part, for matching
    except sf.LibsndfileError:
        pass                                      # e.g. aac: listed, playable after "open in editor"
    _seen[str(p)] = (stamp, out)
    return out


def listing():
    base = root()
    dirs = sorted((rel(p) for p in base.rglob("*") if p.is_dir()), key=str.lower)
    files = [{"path": rel(p), "name": p.name, "folder": rel(p.parent), "size": p.stat().st_size,
              "modified": p.stat().st_mtime, "number": names.number_of(p.stem)} | _facts(p) for p in _files()]
    files.sort(key=lambda f: (f["folder"].lower(), f["name"].lower()))
    return {"root": str(base), "folders": dirs, "files": files}


def next_number(folder=""):
    if settings()["numbering"] == "folder":
        d = resolve(folder, exists=False)
        found = [p for p in d.iterdir() if p.is_file()] if d.is_dir() else []
    else:
        found = _files()
    return max((names.number_of(p.stem) or 0 for p in found), default=0) + 1


def clean_folder(text):
    return "/".join(c for c in (names.clean(x) for x in str(text or "").replace("\\", "/").split("/")) if c)


def make_folder(name):
    p = resolve(clean_folder(name), exists=False)
    if p == root():
        raise Problem("give the folder a name")
    if p.exists():
        raise Problem("this folder already exists")
    p.mkdir(parents=True)
    return rel(p)


def _write_wav(p, x, sr, bits, meta):
    with sf.SoundFile(p, "x" if not p.exists() else "w", sr, x.shape[1], f"PCM_{bits}", format="WAV") as f:
        f.comment = json.dumps({"samplelab": meta})
        f.write(np.clip(x, -1, 1))


def save(x, sr, bits, folder, parts, use, meta):
    """Write a new sample; the number is chosen here so two saves never get the same one."""
    with lock:
        d = resolve(clean_folder(folder), exists=False)
        d.mkdir(parents=True, exist_ok=True)
        stem = names.build(parts, use, next_number(rel(d)))
        p, tmp = d / f"{stem}.wav", d / ".samplelab.part"
        if p.exists():
            raise Problem(f"{p.name} already exists. change the name or switch numbering on")
        try:
            _write_wav(tmp, x, sr, bits, meta | {"parts": parts, "use": use})
            tmp.rename(p)                         # refuses to overwrite on Windows
        finally:
            tmp.unlink(missing_ok=True)
        return rel(p)


def move(paths, folder):
    with lock:
        d = resolve(folder)
        if not d.is_dir():
            raise Problem("not a folder")
        todo = [(p, d / p.name) for p in map(resolve, paths) if p.parent != d]
        taken = [t.name for _, t in todo if t.exists()]
        if taken or len({t for _, t in todo}) < len(todo):   # check all first, so nothing is half done
            raise Problem(f"already in that folder: {', '.join(taken) or 'two files with the same name'}")
        for p, t in todo:
            p.rename(t)
        return [rel(t) for _, t in todo]


def rename(path, stem=None, parts=None, use=None):
    """Either a free name, or rebuilt from the parts while keeping the number."""
    with lock:
        p = resolve(path)
        if p == root() or (p.is_dir() and parts):
            raise Problem("this cannot be renamed")
        if parts is not None:
            number = names.number_of(p.stem) or next_number(rel(p.parent))
            stem = names.build(parts, use or {}, number)
        stem = names.clean(stem)
        if not stem:
            raise Problem("the name is empty")
        t = p.with_name(stem + ("" if p.is_dir() else p.suffix.lower()))
        if t.exists() and str(t).lower() != str(p).lower():
            raise Problem(f"{t.name} already exists")
        meta = None if p.is_dir() else _facts(p)["meta"]
        if parts is not None and meta:            # our own file: keep the stored facts up to date
            info = sf.info(p)
            x, sr = sf.read(p, dtype="float32", always_2d=True)
            tmp = p.with_name(".samplelab.part")
            try:
                _write_wav(tmp, x, sr, 16 if info.subtype == "PCM_16" else 24, meta | {"parts": parts, "use": use})
                tmp.replace(p)
            finally:
                tmp.unlink(missing_ok=True)
        p.rename(t)
        return rel(t)


def trash(paths):
    """To the Recycle Bin, never a hard delete."""
    with lock:
        found = [resolve(p) for p in paths]
        for p in found:
            if p == root():
                raise Problem("that is the whole sample folder")
            if p.is_dir() and any(p.iterdir()):
                raise Problem("only empty folders can be deleted here")
        for p in found:
            send2trash(str(p))
