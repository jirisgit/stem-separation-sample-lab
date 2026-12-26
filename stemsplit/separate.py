"""Chunked separation. Streams from and to disk, so long videos do not fill the RAM."""
import math
import threading
import time
from pathlib import Path

import numpy as np
import soundfile as sf
import torch

from . import model as net
from .instruments import CONTAINS, STEMS, is_group, without_overlaps

SR = net.SAMPLE_RATE
CHUNK = 10 * SR
OVERLAP = {"fast": 1 * SR, "best": 5 * SR}  # crossfaded samples between chunks
REST = "rest"

_model = None
_lock = threading.Lock()


class Cancelled(Exception):
    pass


def get_model():
    global _model
    with _lock:
        if _model is None:
            _model = net.load(len(STEMS))
        return _model


def _device(m):
    return m.window.device


def chunk_starts(total, overlap):
    step = CHUNK - overlap
    return list(range(0, max(total - overlap, 1), step))


def separate(mix_path, out_dir, stems, quality="fast", progress=None, cancelled=None):
    """Write <stem>.wav for each stem next to each other in out_dir."""
    m, overlap = get_model(), OVERLAP[quality]
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    fade = torch.linspace(0, 1, overlap + 2)[1:-1]
    heads = [STEMS.index(s) for s in stems]
    part = {s: out_dir / f"{s}.part" for s in stems}
    files, ok = {}, False
    try:
        with sf.SoundFile(mix_path) as src:
            total = src.frames
            starts = chunk_starts(total, overlap)
            for s in stems:
                files[s] = sf.SoundFile(part[s], "w", SR, 2, "PCM_24", format="RF64")
            tails = [None] * len(stems)
            began = time.time()
            for i, start in enumerate(starts):
                if cancelled and cancelled():
                    raise Cancelled
                # The last chunk reaches back so it is full of music: the model does badly on a
                # few seconds followed by silence. The extra lead-in is dropped again below.
                lead = start - min(start, max(0, total - CHUNK))
                src.seek(start - lead)
                audio = torch.from_numpy(src.read(CHUNK, dtype="float32", always_2d=True).T.copy())
                n = audio.shape[1]
                padded = torch.nn.functional.pad(audio, (0, CHUNK - n)).to(_device(m))
                last = i == len(starts) - 1
                with torch.inference_mode():
                    spec = m.stft(padded)
                    feats = m.features(spec) if padded.abs().max() > 1e-5 else None
                    for j, (s, head) in enumerate(zip(stems, heads)):
                        if feats is None:  # digital silence
                            y = torch.zeros(2, n - lead)
                        else:
                            y = m.istft(m.masked(feats, spec, head), CHUNK)[:, lead:n].cpu()
                        if tails[j] is not None:
                            y[:, :overlap] = y[:, :overlap] * fade + tails[j]
                        if not last:
                            tails[j] = y[:, -overlap:] * fade.flip(0)
                            y = y[:, :-overlap]
                        files[s].write(y.T.numpy())
                if progress:
                    done = (i + 1) / len(starts)
                    progress(done, (time.time() - began) * (1 / done - 1))
        ok = True
    finally:
        for f in files.values():
            f.close()
        for s in stems:
            if ok:
                part[s].replace(out_dir / f"{s}.wav")
            else:
                part[s].unlink(missing_ok=True)


def mixdown(sources, dst, normalize=True):
    """Sum [(path, gain), ...] into dst. Turned down as a whole if it would clip."""
    def blocks():
        files = [(sf.SoundFile(p), g) for p, g in sources]
        try:
            while True:
                parts = [f.read(SR * 5, dtype="float32", always_2d=True) * g for f, g in files]
                n = max(len(p) for p in parts)
                if not n:
                    return
                out = np.zeros((n, 2), "float32")
                for p in parts:
                    out[:len(p)] += p
                yield out
        finally:
            for f, _ in files:
                f.close()

    peak = max((float(np.abs(b).max()) for b in blocks()), default=0) if normalize else 0
    scale = 0.99 / peak if peak > 0.99 else 1.0
    with sf.SoundFile(dst, "w", SR, 2, "PCM_24", format="RF64") as out:
        for b in blocks():
            out.write(b * scale)


def write_rest(mix_path, out_dir, stems):
    """Everything except the given stems: the original minus their sum."""
    out_dir = Path(out_dir)
    sources = [(mix_path, 1.0)] + [(out_dir / f"{s}.wav", -1.0) for s in without_overlaps(stems)]
    tmp = out_dir / "rest.part"
    mixdown(sources, tmp, normalize=False)
    tmp.replace(out_dir / f"{REST}.wav")


# Whole drum kit and voice rather than their pieces; otherwise single instruments.
_PIECES = CONTAINS["drums"] | CONTAINS["vocal"]
CANDIDATES = [s for s in STEMS if s in ("drums", "vocal") or not (is_group(s) or s in _PIECES)]
MIN_SHARE = 0.01  # of the energy of the mix


def _explain(spec, parts):
    """Greedy: repeatedly take the part that removes most of what is still unexplained."""
    def energy(x):
        return float(x.abs().square().sum())
    total, rest, parts, found = energy(spec), spec, dict(parts), []
    while parts:
        now = energy(rest)
        gain, s = max((now - energy(rest - p), s) for s, p in parts.items())
        if gain < MIN_SHARE * total:
            break
        rest = rest - parts.pop(s)
        found.append((s, gain / total))
    return found


def detect(mix_path, progress=None, cancelled=None, excerpts=4, seconds=5):
    """Listen to the loudest spots across the track and rate every instrument.

    Returns {stem: dB relative to the full mix} for what was heard, loudest first. Similar
    outputs often claim the same sound (a flute also shows up as harmonica), so instruments
    are picked greedily: each must explain sound that the ones before it did not.
    The level comes from the excerpt where the instrument is strongest.
    """
    m, size = get_model(), seconds * SR
    with sf.SoundFile(mix_path) as f:
        total = f.frames
        count = max(1, min(excerpts, total // size))
        loud = []
        for b in f.blocks(SR, dtype="float32", always_2d=True):
            loud.append(float(np.sqrt((b ** 2).mean())))
        picks = []
        for i in range(count):  # loudest second in each equal section
            lo, hi = int(len(loud) * i / count), max(int(len(loud) * (i + 1) / count), 1)
            sec = lo + int(np.argmax(loud[lo:hi] or [0]))
            picks.append(max(0, min(sec * SR - size // 2, total - size)))
        best = {}
        for k, start in enumerate(picks):
            if cancelled and cancelled():
                raise Cancelled
            f.seek(start)
            a = torch.from_numpy(f.read(size, dtype="float32", always_2d=True).T.copy())
            a = torch.nn.functional.pad(a, (0, size - a.shape[1])).to(_device(m))
            if a.abs().max() > 1e-4:
                with torch.inference_mode():
                    spec = m.stft(a)
                    feats = m.features(spec)
                    parts = {s: m.masked(feats, spec, STEMS.index(s)) for s in CANDIDATES}
                    for s, share in _explain(spec, parts):
                        best[s] = max(best.get(s, -120.0), 10 * math.log10(share))
            if progress:
                progress((k + 1) / len(picks), None)
    return dict(sorted(best.items(), key=lambda kv: -kv[1]))
