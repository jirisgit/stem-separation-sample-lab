"""BS-Roformer, inference only.

Compact version of the architecture in ZFTurbo/Music-Source-Separation-Training (MIT),
with parameter names matching its checkpoints. The expensive part (`features`) is shared
by all stems and the per-stem mask heads are cheap, so callers run it once per chunk and
then only the heads they want.
"""
import copy
from pathlib import Path

import torch
from torch import nn
import torch.nn.functional as F

SAMPLE_RATE = 44100
N_FFT, HOP = 2048, 512
DIM, DEPTH, HEADS, DIM_HEAD = 256, 12, 8, 64
BANDS = (2,) * 24 + (4,) * 12 + (12,) * 8 + (24,) * 8 + (48,) * 8 + (128, 129)
BAND_DIMS = tuple(b * 4 for b in BANDS)  # x2 stereo, x2 real/imag

MODEL_FILE = Path(__file__).resolve().parent.parent / "models" / "mvsep_mega_53.ckpt"


class RMSNorm(nn.Module):
    def __init__(self, dim):
        super().__init__()
        self.scale = dim ** 0.5
        self.gamma = nn.Parameter(torch.ones(dim))

    def forward(self, x):
        return F.normalize(x, dim=-1) * (self.scale * self.gamma)


class Rotary(nn.Module):
    def __init__(self):
        super().__init__()
        self.freqs = nn.Parameter(1.0 / 10000 ** (torch.arange(0, DIM_HEAD, 2).float() / DIM_HEAD))

    def forward(self, n):
        angles = torch.arange(n, device=self.freqs.device).float()[:, None] * self.freqs
        return angles.cos(), angles.sin()


def rotate(x, cos_sin):
    cos, sin = cos_sin
    a, b = x[..., 0::2], x[..., 1::2]
    return torch.stack((a * cos - b * sin, b * cos + a * sin), dim=-1).flatten(-2)


class FeedForward(nn.Module):
    def __init__(self):
        super().__init__()
        self.net = nn.Sequential(RMSNorm(DIM), nn.Linear(DIM, DIM * 4), nn.GELU(),
                                 nn.Identity(), nn.Linear(DIM * 4, DIM))

    def forward(self, x):
        return self.net(x)


class Attention(nn.Module):
    def __init__(self, rotary):
        super().__init__()
        inner = HEADS * DIM_HEAD
        self.rotary_embed = rotary
        self.norm = RMSNorm(DIM)
        self.to_qkv = nn.Linear(DIM, inner * 3, bias=False)
        self.to_gates = nn.Linear(DIM, HEADS)
        self.to_out = nn.Sequential(nn.Linear(inner, DIM, bias=False))

    def forward(self, x):
        x = self.norm(x)
        b, n, _ = x.shape
        q, k, v = self.to_qkv(x).view(b, n, 3, HEADS, DIM_HEAD).permute(2, 0, 3, 1, 4)
        pos = self.rotary_embed(n)
        out = F.scaled_dot_product_attention(rotate(q, pos), rotate(k, pos), v)
        out = out * self.to_gates(x).sigmoid().transpose(1, 2)[..., None]
        return self.to_out(out.transpose(1, 2).reshape(b, n, -1))


class Transformer(nn.Module):
    def __init__(self, rotary):
        super().__init__()
        self.layers = nn.ModuleList([nn.ModuleList([Attention(rotary), FeedForward()])])

    def forward(self, x):
        for attn, ff in self.layers:
            x = attn(x) + x
            x = ff(x) + x
        return x


class BandSplit(nn.Module):
    def __init__(self):
        super().__init__()
        self.to_features = nn.ModuleList(
            nn.Sequential(RMSNorm(d), nn.Linear(d, DIM)) for d in BAND_DIMS)

    def forward(self, x):
        return torch.stack([f(p) for p, f in zip(x.split(BAND_DIMS, -1), self.to_features)], -2)


class MaskEstimator(nn.Module):
    def __init__(self):
        super().__init__()
        hidden = DIM * 2
        self.to_freqs = nn.ModuleList(
            nn.Sequential(nn.Sequential(nn.Linear(DIM, hidden), nn.Tanh(), nn.Linear(hidden, d * 2)),
                          nn.GLU(-1)) for d in BAND_DIMS)

    def forward(self, x):
        return torch.cat([f(p) for p, f in zip(x.unbind(-2), self.to_freqs)], -1)


class BSRoformer(nn.Module):
    def __init__(self, num_stems):
        super().__init__()
        time_rot, freq_rot = Rotary(), Rotary()
        self.layers = nn.ModuleList(
            nn.ModuleList([Transformer(time_rot), Transformer(freq_rot)]) for _ in range(DEPTH))
        self.final_norm = RMSNorm(DIM)
        self.band_split = BandSplit()
        self.mask_estimators = nn.ModuleList(MaskEstimator() for _ in range(num_stems))
        self.register_buffer("window", torch.hann_window(N_FFT), persistent=False)

    def stft(self, audio):
        """(2, samples) -> complex (2, freq, time)"""
        return torch.stft(audio, N_FFT, HOP, window=self.window, return_complex=True)

    def features(self, spec):
        s, f, t = spec.shape
        # (time, freq * channel * real/imag), channels interleaved per frequency
        x = torch.view_as_real(spec).permute(2, 1, 0, 3).reshape(1, t, f * s * 2)
        x = self.band_split(x)[0]                       # time, band, dim
        for time_tf, freq_tf in self.layers:
            # In slices: same result, much lower peak memory.
            x = torch.cat([time_tf(p) for p in x.transpose(0, 1).split(12)]).transpose(0, 1)
            x = torch.cat([freq_tf(p) for p in x.split(172)])
        return self.final_norm(x)

    def masked(self, features, spec, stem):
        """Complex spectrogram of one stem."""
        s, f, t = spec.shape
        head = self.mask_estimators[stem]
        if next(head.parameters()).dtype != features.dtype:
            head = copy.deepcopy(head).to(features)
        mask = head(features).view(t, f, s, 2)
        out = spec * torch.view_as_complex(mask.contiguous()).permute(2, 1, 0)
        out[:, 0] = 0  # the model was trained with DC removed
        return out

    def istft(self, spec, length):
        return torch.istft(spec, N_FFT, HOP, window=self.window, length=length)


def load(num_stems, path=MODEL_FILE):
    if not Path(path).exists():
        raise FileNotFoundError(f"Model file is missing: {path}. Run setup.ps1 to download it.")
    # weights_only: never unpickle arbitrary code from a downloaded file.
    state = torch.load(path, map_location="cpu", weights_only=True, mmap=True)
    for key in ("state_dict", "state", "model_state_dict"):
        if key in state:
            state = state[key]
    with torch.device("meta"):
        model = BSRoformer(num_stems)
    # Each block repeats the shared rotary frequencies; names must otherwise match exactly.
    model.load_state_dict(state, strict=True, assign=True)
    model.window = torch.hann_window(N_FFT)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    # Weights are stored as float16, which is slow on a CPU. Expand the shared part only: the
    # 53 heads stay memory-mapped and are expanded when used (cheap next to `features`).
    for name, part in model.named_children():
        if name != "mask_estimators" or device != "cpu":
            part.float().to(device)
    model.window = model.window.to(device)
    return model.eval().requires_grad_(False)
