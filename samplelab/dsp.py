"""Tempo, beats, key, scale, pitch and sound events. Works on 22.05 kHz mono."""
import math

import numpy as np
from scipy.fft import irfft, rfft
from scipy.ndimage import maximum_filter1d, median_filter, uniform_filter1d

SR = 22050
HOP = 256
FPS = SR / HOP
WIN = 1024
CHROMA_WIN, CHROMA_FFT, CHROMA_HOP = 8192, 16384, 4096
LOW, HIGH = 40, 96            # MIDI range for chords; lower semitones are too close to tell apart
NOTES = ["c", "c#", "d", "d#", "e", "f", "f#", "g", "g#", "a", "a#", "b"]

SCALES = {
    "major": (0, 2, 4, 5, 7, 9, 11), "minor": (0, 2, 3, 5, 7, 8, 10),
    "major_pentatonic": (0, 2, 4, 7, 9), "minor_pentatonic": (0, 3, 5, 7, 10),
    "blues": (0, 3, 5, 6, 7, 10), "dorian": (0, 2, 3, 5, 7, 9, 10),
    "mixolydian": (0, 2, 4, 5, 7, 9, 10), "phrygian": (0, 1, 3, 5, 7, 8, 10),
    "harmonic_minor": (0, 2, 3, 5, 7, 8, 11),
}
_MAJOR = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
_MINOR = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])


# ---------- features, computed in one pass over a stream of blocks ----------

def _mel_bank(bands=40, lo=30, hi=10000):
    mel = lambda f: 2595 * np.log10(1 + f / 700)
    edges = 700 * (10 ** (np.linspace(mel(lo), mel(hi), bands + 2) / 2595) - 1)
    f = np.fft.rfftfreq(WIN, 1 / SR)
    up = (f - edges[:-2, None]) / np.diff(edges)[:-1, None]
    down = (edges[2:, None] - f) / np.diff(edges)[1:, None]
    bank = np.maximum(0, np.minimum(up, down))
    empty = bank.sum(1) == 0                      # narrow low bands may fall between two bins
    bank[empty, np.abs(f[None] - edges[1:-1][empty, None]).argmin(1)] = 1
    return bank.astype("float32")


_BANK = _mel_bank()
LOW_BANDS = 5                 # up to about 250 Hz
_HANN = np.hanning(WIN + 1)[:-1].astype("float32")
_CHANN = np.hanning(CHROMA_WIN + 1)[:-1].astype("float32")


def _frames(x, win, hop):
    return np.lib.stride_tricks.sliding_window_view(x, win)[::hop]


def _semitones(spec):
    """Strongest bin in each semitone band; (frames, HIGH - LOW)."""
    out = np.empty((len(spec), HIGH - LOW), "float32")
    for i, m in enumerate(range(LOW, HIGH)):
        f = 440 * 2 ** ((m - 69) / 12)
        a = int(np.ceil(f * 2 ** (-0.5 / 12) * CHROMA_FFT / SR))
        b = int(f * 2 ** (0.5 / 12) * CHROMA_FFT / SR) + 1
        out[:, i] = spec[:, a:max(b, a + 1)].max(1)
    return out


_HARMONICS = ((0, 1.0), (12, .6), (19, .45), (24, .35), (28, .25), (31, .2))


def _note_weights(semis, voices=4):
    """Repeatedly take the strongest fundamental and remove its overtones. A single bass note
    otherwise looks like a major chord."""
    n, width = semis.shape
    # Only clear peaks: wind, rumble and thumps have energy but no notes.
    side = np.pad(semis, ((0, 0), (2, 2)), mode="reflect")
    near = np.maximum(side[:, 1:-3], side[:, 3:-1])
    peak = (semis > 2.5 * np.maximum(side[:, :-4], side[:, 4:])) & (semis >= near)
    peak[:, :2] = False
    tonal = np.where(peak, semis, 0).max(1) > 0.35 * semis.max(1)
    semis = np.where(peak & tonal[:, None], semis, 0)
    left, got, rows = semis.copy(), np.zeros((n, width), "float32"), np.arange(n)
    first = None
    for _ in range(voices):
        sal = np.zeros_like(left)
        for off, w in _HARMONICS:
            sal[:, :width - off] += w * left[:, off:]
        # a fundamental needs energy of its own, or an octave error creeps in
        sal[left < 0.12 * left.max(1, keepdims=True)] = 0
        k = sal.argmax(1)
        amp = left[rows, k].copy()
        first = np.maximum(amp, 1e-9) if first is None else first
        amp[amp < 0.2 * first] = 0
        got[rows, k] += np.sqrt(amp)
        for off, _w in _HARMONICS:
            j = k + off
            ok = j < width
            left[rows[ok], j[ok]] = 0
            for d in (-1, 1):   # spectral leakage into the neighbours
                j2 = j + d
                ok = (j2 >= 0) & (j2 < width)
                hit, col = rows[ok], j2[ok]
                left[hit, col] = np.where(left[hit, col] < 0.6 * amp[ok], 0, left[hit, col])
    return got


def features(blocks):
    """{'env': onset strength, 'rms': level in dB per HOP, 'notes': weights per CHROMA_HOP}."""
    env, rms, notes, melody = [], [], [], []
    buf = np.zeros(WIN // 2, "float32")
    cbuf = np.zeros(CHROMA_WIN // 2, "float32")
    pbuf, prev = np.zeros(0, "float32"), None

    def run(final=False):
        nonlocal buf, cbuf, pbuf, prev
        if final:
            buf = np.concatenate([buf, np.zeros(WIN // 2, "float32")])
            cbuf = np.concatenate([cbuf, np.zeros(CHROMA_WIN // 2, "float32")])
        if len(buf) >= WIN:
            fr = _frames(buf, WIN, HOP)
            mag = np.abs(rfft(fr * _HANN, axis=1)) * (2 / _HANN.sum())
            mel = np.log1p(1000 * (mag @ _BANK.T))
            before = mel[:1].repeat(2, 0) if prev is None else prev
            both = np.concatenate([before, mel])
            rise = np.maximum(0, both[2:] - both[:-2])
            env.append(rise.mean(1) + rise[:, :LOW_BANDS].mean(1))   # kick and bass carry the beat
            prev = both[-2:]
            mid = fr[:, WIN // 2 - HOP:WIN // 2 + HOP]
            rms.append(10 * np.log10((mid ** 2).mean(1) + 1e-10))
            buf = buf[len(fr) * HOP:]
        if len(cbuf) >= CHROMA_WIN:
            fr = _frames(cbuf, CHROMA_WIN, CHROMA_HOP)
            mag = np.abs(rfft(fr * _CHANN, CHROMA_FFT, axis=1)).astype("float32")
            notes.append(_note_weights(_semitones(mag)))
            cbuf = cbuf[len(fr) * CHROMA_HOP:]
        if len(pbuf) >= PITCH_NEED:
            count = (len(pbuf) - PITCH_NEED) // CHROMA_HOP * 2 + 1
            melody.append(_yin(_frames(pbuf, PITCH_NEED, CHROMA_HOP // 2)[:count]))
            pbuf = pbuf[count * CHROMA_HOP // 2:]

    for b in blocks:
        for i in range(0, len(b), SR * 20):
            part = b[i:i + SR * 20].astype("float32", copy=False)
            buf, cbuf, pbuf = (np.concatenate([b, part]) for b in (buf, cbuf, pbuf))
            run()
    run(final=True)
    cat = lambda xs, empty: np.concatenate(xs) if xs else empty
    return {"env": cat(env, np.zeros(0, "float32")), "rms": cat(rms, np.zeros(0, "float32")),
            "notes": cat(notes, np.zeros((0, HIGH - LOW), "float32")),
            "melody": cat(melody, np.zeros((0, 4)))}


# ---------- tempo and beats ----------

def _flatten(env):
    e = np.maximum(0, env - uniform_filter1d(env, int(FPS)))
    s = e.std()
    return e / s if s > 1e-6 else e * 0


_BPMS = np.arange(50, 210, 0.25)
MIN_CONF = 0.22


def tempo(env):
    """(bpm, confidence 0..1) of one stretch of onset strength."""
    n = len(env)
    if n < 2.5 * FPS or not env.any():
        return 0.0, 0.0
    e = env - env.mean()
    size = 2 ** math.ceil(math.log2(2 * n))
    ac = irfft(np.abs(rfft(e, size)) ** 2, size)[:n]
    ac = ac / (ac[0] + 1e-9) * n / np.maximum(n - np.arange(n), n / 4)
    ac = np.maximum(ac, maximum_filter1d(ac, 3) * 0.98)     # beats fall between frames
    lag = 60 * FPS / _BPMS
    at = lambda m: np.interp(lag * m, np.arange(n), ac, right=0)
    usable = [m for m in (1, 2, 3, 4) if lag.min() * m < n * 0.75]
    strength = sum(at(m) / m for m in usable) / sum(1 / m for m in usable)
    prior = np.exp(-0.5 * (np.log2(_BPMS / 108) / 0.75) ** 2)
    best = int(np.argmax(np.maximum(strength, 0) * prior))
    conf = float(np.clip(max(strength[best], 0), 0, 1))
    return float(_BPMS[best]), conf


def _track(env, period):
    """Dynamic programming beat tracker (Ellis 2007); period may change from frame to frame."""
    n = len(env)
    score, back = env.astype("float64").copy(), np.full(n, -1)
    table = {}
    for t in range(n):
        p = period[t]
        if p not in table:
            lags = np.arange(max(1, int(p * 0.6)), int(p * 1.6) + 1)
            table[p] = (lags, -100 * np.log(lags / p) ** 2)
        lags, cost = table[p]
        lags = lags[:np.searchsorted(lags, t, "right")]
        if len(lags):
            cand = score[t - lags] + cost[:len(lags)]
            k = cand.argmax()
            if cand[k] > 0:
                score[t] += cand[k]
                back[t] = t - lags[k]
    if not n:
        return np.zeros(0, int)
    tail = max(0, n - int(period[-1] * 1.2))
    t, beats = tail + int(score[tail:].argmax()), []
    while t >= 0:
        beats.append(t)
        t = back[t]
    return np.array(beats[::-1])


def _refine(beats, bpm):
    """Steady-tempo fit through beat times (seconds)."""
    if len(beats) < 4:
        return bpm
    idx = np.concatenate([[0], np.cumsum(np.maximum(1, np.round(np.diff(beats) * bpm / 60)))])
    keep = np.ones(len(beats), bool)
    for _ in range(3):
        if keep.sum() < 3:
            return bpm
        slope, icpt = np.polyfit(idx[keep], beats[keep], 1)
        err = np.abs(beats - (slope * idx + icpt))
        keep = err < max(0.02, 2 * np.median(err))
    fine = 60 / slope if slope > 0 else bpm
    return float(fine) if abs(fine / bpm - 1) < 0.06 else bpm


def rhythm(env):
    """{'bpm', 'confidence', 'beats': [s]}; beats only where a pulse was found."""
    env = _flatten(env)
    n, size = len(env), int(24 * FPS)
    starts = list(range(0, max(1, n - size // 2), size)) if n > 1.5 * size else [0]
    ends = starts[1:] + [n]
    got = [tempo(env[a:b]) for a, b in zip(starts, ends)]
    good = [(b, c) for b, c in got if c >= MIN_CONF]
    if not good:
        best = max(got, key=lambda g: g[1])
        return {"bpm": None, "confidence": round(best[1], 2), "beats": []}
    # The tempo that most stretches agree on (within 4 %).
    main = max(good, key=lambda g: sum(c for b, c in good if abs(b / g[0] - 1) < 0.04))[0]
    period, active, last = np.empty(n), np.zeros(n, bool), main
    for (a, b), (bpm, conf) in zip(zip(starts, ends), got):
        if conf >= MIN_CONF:
            for f in (0.5, 2, 2 / 3, 1.5):      # same pulse, counted differently
                if abs(bpm * f / main - 1) < 0.05:
                    bpm *= f
            last = bpm
            active[a:b] = True
        period[a:b] = round(60 * FPS / last, 2)
    beats = _track(env, period)
    beats = beats[active[beats]]
    # sub-frame position from a parabola through the onset peak
    out = beats.astype(float)
    ok = (beats > 0) & (beats < n - 1)
    l, c, r = env[beats[ok] - 1], env[beats[ok]], env[beats[ok] + 1]
    curve = l - 2 * c + r
    out[ok] += np.where(curve < -1e-6, 0.5 * (l - r) / np.where(curve < -1e-6, curve, 1), 0).clip(-.5, .5)
    # The flux peaks one hop before the frame centre because it compares two hops back.
    times = np.maximum(0, out) / FPS
    fits, weights = [], []
    for (a, b), (_, conf) in zip(zip(starts, ends), got):
        sel = times[(times >= a / FPS) & (times < b / FPS)]
        if conf >= MIN_CONF and len(sel) >= 4:
            fits.append(_refine(sel, 60 * FPS / period[a]))
            weights.append(conf)
    if fits:
        near = [(f, w) for f, w in zip(fits, weights) if abs(f / main - 1) < 0.05] or [(main, 1)]
        main = _weighted_median(*zip(*near))
    # A few steady bars do not give a long free jam a tempo; their beats are still marked.
    steady = len(good) >= 0.25 * len(got)
    return {"bpm": round(float(main), 1) if steady else None, "beats": [round(float(t), 4) for t in times],
            "confidence": round(float(np.mean([c for _, c in good])), 2)}


def _weighted_median(v, w):
    o = np.argsort(v)
    v, w = np.asarray(v)[o], np.asarray(w)[o]
    return float(v[np.searchsorted(np.cumsum(w), w.sum() / 2)])


def onsets(env):
    """Times of clear attacks, for snapping."""
    e = _flatten(env)
    if not e.any():
        return []
    peak = (e == maximum_filter1d(e, 7)) & (e > 1.2)
    return [round(float(t), 4) for t in np.flatnonzero(peak) / FPS]


def events(rms, gap=0.35, shortest=0.04):
    """Stretches louder than the background: [[start, end, peak dB], ...]."""
    if not len(rms):
        return []
    level = maximum_filter1d(rms, 3)
    floor, top = np.percentile(rms, 10), rms.max()
    if top - floor < 9 or top < -65:
        return []
    on = max(floor + max(8, 0.3 * (top - floor)), -70)
    off = max(floor + max(4, 0.15 * (top - floor)), -76)
    loud, runs, start = level > on, [], None
    held = level > off
    edges = np.flatnonzero(np.diff(np.concatenate([[0], held.astype(np.int8), [0]])))
    for a, b in edges.reshape(-1, 2):
        if loud[a:b].any():
            if runs and (a - runs[-1][1]) / FPS < gap:
                runs[-1][1] = b
            else:
                runs.append([a, b])
    return [[round(float(max(0, a - 1) / FPS), 3), round(float(b / FPS), 3),
             round(float(rms[a:b].max()), 1)] for a, b in runs if (b - a) / FPS >= shortest]


# ---------- key and scale ----------

def _single_line(melody):
    """(chroma, bass) when the recording is mostly one note at a time, else None."""
    if len(melody) < 4:
        return None
    midi, doubt, power, base = melody.T
    heard = power > 0.003 * np.percentile(power, 98)
    sure = heard & (doubt < 0.12) & (base > 0.05)
    if not heard.any() or sure.sum() < max(4, 0.55 * heard.sum()):
        return None
    chroma = np.bincount(np.round(midi[sure]).astype(int) % 12, np.sqrt(power[sure]), 12)
    chroma = np.where(chroma < 0.012 * chroma.sum(), 0, chroma)          # slides, wrong frames
    chroma /= chroma.sum()
    return chroma, chroma


def key(f):
    """{'root', 'scale', 'confidence', 'alternatives'} from features()."""
    nothing = {"root": None, "scale": None, "confidence": 0.0, "alternatives": []}
    notes, line = f["notes"], _single_line(f["melody"])
    if line:
        chroma, bass = line
    else:
        if not len(notes) or notes.sum() <= 0:
            return nothing
        level = notes.sum(1)
        if (level > 0).mean() < 0.3:                     # hardly any tones in here
            return nothing
        notes = notes[level > 0.1 * np.percentile(level, 95)]
        pcs = np.arange(LOW, HIGH) % 12
        chroma = np.bincount(pcs, notes.sum(0), 12)
        low = np.where(notes > 0, 1, 0).argmax(1)        # lowest sounding note per frame
        bass = np.bincount(pcs[low], notes[np.arange(len(notes)), low], 12)
        chroma, bass = chroma / chroma.sum(), bass / max(bass.sum(), 1e-9)
    if (chroma > 0.03).sum() < 3:                        # one or two notes are not a scale
        return nothing
    cands = []
    for root in range(12):
        c, b = np.roll(chroma, -root), np.roll(bass, -root)
        for kind, prof in (("major", _MAJOR), ("minor", _MINOR)):
            # A scale with the wrong third cannot be right, however well the rest fits.
            wrong = max(0, c[4] - c[3]) if kind == "minor" else max(0, c[3] - c[4])
            cands.append((float(np.corrcoef(c, prof)[0, 1]) + 0.5 * b[0] - 4 * wrong, root, kind))
    cands.sort(reverse=True)
    out = []
    for score, root, kind in cands[:4]:
        c = np.roll(chroma, -root)
        third = 3 if kind == "minor" else 4
        best = max(((c[list(s)].sum() - 0.035 * sum(c[d] < 0.02 for d in s)
                     - 0.004 * len(s), name)
                    for name, s in SCALES.items() if third in s))
        out.append({"root": NOTES[root], "scale": best[1], "score": round(score, 3)})
    flat = 1 - min(1, chroma.std() / 0.035)              # noise spreads over all twelve notes
    conf = float(np.clip((cands[0][0] - 0.35) * (1 - flat), 0, 1))
    if conf < 0.2:
        return nothing | {"confidence": round(conf, 2)}
    return {"root": out[0]["root"], "scale": out[0]["scale"], "confidence": round(conf, 2),
            "alternatives": [{"root": o["root"], "scale": o["scale"]} for o in out[1:]]}


# ---------- pitch ----------

PITCH_WIN, FMIN, FMAX = 2048, 27.5, 1800
_LAGS = int(SR / FMIN)
PITCH_NEED = PITCH_WIN + _LAGS


def _yin(fr):
    """Per frame: MIDI pitch, doubt (0 = perfectly periodic), power, share of the power in the
    first three harmonics. A chord repeats like one very low note, but has nothing down there."""
    fr = fr - fr.mean(1, keepdims=True)
    size = 8192
    head = rfft(fr[:, :PITCH_WIN], size, axis=1)
    corr = irfft(np.conj(head) * rfft(fr, size, axis=1), size, axis=1)[:, :_LAGS]
    below_hz = np.cumsum(head.real ** 2 + head.imag ** 2, 1)
    sq = np.concatenate([np.zeros((len(fr), 1)), np.cumsum(fr.astype("float64") ** 2, 1)], 1)
    power = sq[:, PITCH_WIN:PITCH_WIN + _LAGS] - sq[:, :_LAGS]
    diff = np.maximum(power[:, :1] + power - 2 * corr, 0)
    norm = np.ones_like(diff)
    norm[:, 1:] = diff[:, 1:] * np.arange(1, _LAGS) / np.maximum(np.cumsum(diff[:, 1:], 1), 1e-12)
    lo = int(SR / FMAX)
    zone = norm[:, lo:]
    below = zone < 0.15
    first = np.where(below.any(1), below.argmax(1), zone.argmin(1))
    out = np.empty((len(fr), 4))
    for i, k in enumerate(first):
        z = zone[i]
        while k + 1 < len(z) and z[k + 1] < z[k]:
            k += 1
        doubt, shift = z[k], 0
        if 0 < k < len(z) - 1:
            a, b, c = z[k - 1:k + 2]
            shift = 0.5 * (a - c) / (a - 2 * b + c) if a - 2 * b + c > 1e-9 else 0
        else:
            doubt = 1
        hz = SR / (lo + k + shift)
        base = below_hz[i, min(size // 2, int(3.5 * hz * size / SR))] / max(below_hz[i, -1], 1e-12)
        out[i] = 69 + 12 * math.log2(hz / 440), doubt, power[i, 0], base
    return out


def pitch(x):
    """Main note of a sound: {'note', 'octave', 'hz', 'cents', 'confidence'}."""
    none = {"note": None, "octave": None, "hz": None, "cents": None, "confidence": 0.0}
    if len(x) < int(0.03 * SR) or np.abs(x).max() < 1e-4:
        return none
    if len(x) < PITCH_NEED + 512:
        x = np.concatenate([x, np.zeros(PITCH_NEED + 512 - len(x), x.dtype)])
    fr = _frames(x, PITCH_NEED, 512)
    if len(fr) > 1200:
        fr = fr[np.linspace(0, len(fr) - 1, 1200).astype(int)]
    midi, doubt, power, _ = _yin(fr).T
    top = power.max()
    heard = power >= 0.003 * top
    ok = heard & (doubt <= 0.35)
    audible = np.sqrt(power[heard]).sum()
    midi, weight = midi[ok], np.sqrt(power[ok]) * (1 - doubt[ok])
    if not len(midi):
        return none
    midi, weight = np.array(midi), np.array(weight)
    votes = [(weight[np.abs(midi - m) < 0.6].sum(), m) for m in np.unique(np.round(midi, 1))]
    share, center = max(votes)
    near = np.abs(midi - center) < 0.6
    m = float(np.average(midi[near], weights=weight[near]))
    # share of the whole audible sound, pitched or not
    conf = float(share / max(audible, 1e-9))
    if conf < 0.4:
        return none | {"confidence": round(conf, 2)}
    n = round(m)
    return {"note": NOTES[n % 12], "octave": n // 12 - 1, "hz": round(440 * 2 ** ((m - 69) / 12), 1),
            "cents": round((m - n) * 100), "confidence": round(conf, 2)}


# ---------- everything together ----------

def analyze(x):
    """A selection, mono at SR."""
    f = features([x])
    r, k = rhythm(f["env"]), key(f)
    p = pitch(x)
    if k["root"] and p["confidence"] < 0.75:      # a phrase has a scale, not a pitch
        p |= {"note": None, "octave": None, "hz": None, "cents": None}
    return {**r, "pitch": p, "key": k}


def analyze_stream(blocks):
    """A whole recording of any length."""
    f = features(blocks)
    r = rhythm(f["env"])
    rms, sec = f["rms"], int(FPS)
    quiet = None
    if len(rms) >= sec:   # digital silence says nothing about the background noise
        mean = uniform_filter1d(rms, sec)[sec // 2:len(rms) - sec // 2 or None]
        mean = np.where(mean < -85, 0, mean)
        quiet = round(float(mean.argmin() / FPS), 2)
    return {**r, "key": key(f), "onsets": onsets(f["env"]), "events": events(rms),
            "quiet": quiet}
