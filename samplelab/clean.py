"""Clean-up of a cut. Input and output are float32 arrays (samples, channels)."""
import numpy as np
from scipy.ndimage import uniform_filter
from scipy.signal import butter, filtfilt, iirnotch, istft, sosfiltfilt, stft

N = 2048


def _pad(n):
    return min(n - 1, 4800)


def highpass(x, sr, hz):
    return sosfiltfilt(butter(2, hz, "high", fs=sr, output="sos"), x, axis=0, padlen=_pad(len(x)))


def dehum(x, sr, base):
    for k in range(1, 7):
        if base * k < sr / 2.2:
            b, a = iirnotch(base * k, 30, sr)
            x = filtfilt(b, a, x, axis=0, padlen=_pad(len(x)))
    return x


def noise_profile(noise, sr):
    """Typical power per frequency and channel."""
    return np.median(_spec(noise, sr).real ** 2 + _spec(noise, sr).imag ** 2, axis=-1) / np.log(2)


def _spec(x, sr):
    return stft(x.T, sr, nperseg=N, noverlap=N * 3 // 4)[2]


def denoise(x, sr, profile, strength):
    """strength 0..1. Spectral subtraction with a smoothed gain, so it does not tinkle."""
    s = _spec(x, sr)
    power = s.real ** 2 + s.imag ** 2
    smooth = uniform_filter(power, (0, 3, 5) if s.ndim == 3 else (3, 5))
    over = 1 + 4 * strength
    floor = 10 ** (-(6 + 30 * strength) / 20)
    gain = np.sqrt(np.maximum(1 - over * profile[..., None] / np.maximum(smooth, 1e-20), 0))
    gain = np.maximum(uniform_filter(gain, (0, 3, 3)), floor)
    y = istft(s * gain, sr, nperseg=N, noverlap=N * 3 // 4)[1].T
    out = np.zeros_like(x)
    n = min(len(x), len(y))
    out[:n] = y[:n]
    return out


def trim(x, sr, below=45):
    """Cut silence at both ends, keeping 5 ms before and 30 ms after."""
    level = np.abs(x).max(1)
    loud = np.flatnonzero(level > level.max() * 10 ** (-below / 20))
    if not len(loud) or not level.max():
        return x
    return x[max(0, loud[0] - int(.005 * sr)):loud[-1] + int(.03 * sr)]


def fade(x, sr, fin, fout):
    x = x.copy()
    a, b = min(int(fin / 1000 * sr), len(x)), min(int(fout / 1000 * sr), len(x))
    if a:
        x[:a] *= np.linspace(0, 1, a, dtype=x.dtype)[:, None]
    if b:
        x[-b:] *= np.linspace(1, 0, b, dtype=x.dtype)[:, None]
    return x


def apply(x, sr, opts, noise=None):
    """opts: highpass (Hz), hum (50/60), denoise (0..1), trim, mono, normalize (dB), fade_in/out (ms)."""
    o = opts or {}
    if len(x) > N:
        chain = []
        if o.get("highpass"):
            chain.append(lambda y: highpass(y, sr, float(o["highpass"])))
        if o.get("hum"):
            chain.append(lambda y: dehum(y, sr, float(o["hum"])))
        for f in chain:
            x = f(x)
            noise = f(noise) if noise is not None and len(noise) > N else None
        if o.get("denoise") and noise is not None:
            x = denoise(x, sr, noise_profile(noise, sr), float(o["denoise"]))
    if o.get("mono"):
        x = x.mean(1, keepdims=True)
    if o.get("trim"):
        x = trim(x, sr)
    if o.get("normalize") is not None and np.abs(x).max() > 1e-6:
        x = x * (10 ** (float(o["normalize"]) / 20) / np.abs(x).max())
    return fade(np.asarray(x, "float32"), sr, float(o.get("fade_in") or 0), float(o.get("fade_out") or 0))
