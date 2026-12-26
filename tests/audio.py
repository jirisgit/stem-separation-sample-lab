"""Synthetic sounds with known tempo, notes and timing."""
import numpy as np


def hz(midi):
    return 440 * 2 ** ((midi - 69) / 12)


def pluck(midi, seconds, sr=22050):
    t = np.arange(int(seconds * sr)) / sr
    tone = sum(a * np.sin(2 * np.pi * hz(midi) * k * t) * np.exp(-2.5 * t * k ** .5)
               for k, a in enumerate((1, .8, .5, .35, .2, .1), 1))
    return (tone * np.minimum(1, t / .004)).astype("float32")


def kick(sr=22050):
    t = np.arange(int(.25 * sr)) / sr
    return (np.sin(2 * np.pi * (50 * t + 4 * (1 - np.exp(-30 * t)))) * np.exp(-14 * t)).astype("float32")


def noise(seconds, level=.003, sr=22050, seed=0):
    return np.random.default_rng(seed).normal(0, level, int(seconds * sr)).astype("float32")


def place(x, sound, at, sr=22050, gain=1.0):
    i = round(at * sr)
    n = min(len(sound), len(x) - i)
    if n > 0:
        x[i:i + n] += gain * sound[:n]


def drums(bpm, seconds, sr=22050):
    x, beat = noise(seconds, sr=sr), 60 / bpm
    hat = noise(.05, .3, sr, 5) * np.exp(-80 * np.arange(int(.05 * sr)) / sr).astype("float32")
    for i in range(int(seconds / beat)):
        place(x, kick(sr), i * beat, sr, .4 if i % 2 == 0 else .25)
        place(x, hat, (i + .5) * beat, sr, .4)
    return x


def line(midis, bpm=100, bars=8, sr=22050, seed=0):
    r, step = np.random.default_rng(seed), 30 / bpm
    x = noise(bars * 8 * step + 1, sr=sr)
    for i in range(bars * 8):
        place(x, pluck(midis[0] if i % 8 == 0 else r.choice(midis), step, sr), i * step, sr, .3 if i % 2 == 0 else .18)
    return x
