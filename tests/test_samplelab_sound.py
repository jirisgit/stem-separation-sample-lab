"""Detection and clean-up, on synthetic sounds with known answers."""
import numpy as np
import pytest

from audio import drums, kick, line, noise, place, pluck
from samplelab import clean, dsp


@pytest.mark.parametrize("bpm", [85, 92.5, 100, 120, 128, 140])
def test_tempo_and_beats(bpm):
    r = dsp.analyze_stream([drums(bpm, 20)])
    assert r["bpm"] == pytest.approx(bpm, abs=.3)
    off = [(b * bpm / 60 + .5) % 1 - .5 for b in r["beats"][1:-1]]
    assert np.abs(off).max() * 60 / bpm < .03 and len(r["beats"]) >= 20 * bpm / 60 - 3


def test_no_music_no_claims():
    hits = noise(20, .003)
    for t in np.sort(np.random.default_rng(3).uniform(0, 19, 20)):
        place(hits, kick(), t)
    for x in (noise(20, .1), hits, np.zeros(22050 * 5, "float32"), kick(), np.zeros(10, "float32")):
        r = dsp.analyze(x)
        assert r["bpm"] is None and r["key"]["root"] is None and r["pitch"]["note"] is None


@pytest.mark.parametrize("midi", range(23, 80, 7))     # low B of a five-string bass and up
@pytest.mark.parametrize("seconds", [.15, 1])
def test_pitch(midi, seconds):
    p = dsp.pitch(pluck(midi, seconds) + noise(seconds))
    assert (p["note"], p["octave"]) == (dsp.NOTES[midi % 12], midi // 12 - 1)


@pytest.mark.parametrize("root", [28, 33, 31])
@pytest.mark.parametrize("scale", dsp.SCALES)
def test_scale_of_a_bass_line(root, scale):
    k = dsp.analyze(line([root + d for d in dsp.SCALES[scale]] + [root + 12]))["key"]
    assert (k["root"], k["scale"]) == (dsp.NOTES[root % 12], scale)


@pytest.mark.parametrize("scale,chords", [("major", [(0, 4), (5, 4), (7, 4), (0, 4)]),
                                          ("minor", [(0, 3), (8, 4), (10, 4), (0, 3)])])
def test_key_of_chords(scale, chords):
    for root in (48, 53, 58):
        x = noise(16)
        for i in range(8):
            step, third = chords[i % 4]
            for n in (0, third, 7):
                place(x, pluck(root + step + n, 2), i * 2, gain=.15)
        k = dsp.analyze(x)["key"]
        assert (k["root"], k["scale"]) == (dsp.NOTES[root % 12], scale)


def test_blocks_give_the_same_result_as_one_piece():
    x = drums(110, 60)
    parts = [x[i:i + 100_003] for i in range(0, len(x), 100_003)]
    a, b = dsp.features([x]), dsp.features(parts)
    for k in a:
        assert a[k].shape == b[k].shape and np.allclose(a[k], b[k], atol=1e-3), k


def test_events_find_the_hits():
    x = noise(12, .002)
    for t in (1, 4, 4.8, 9):
        place(x, kick(), t, gain=.5)
    found = dsp.analyze_stream([x])["events"]
    assert [round(e[0], 1) for e in found] == [1, 4, 4.8, 9] or len(found) == 4 and all(
        abs(e[0] - t) < .06 for e, t in zip(found, (1, 4, 4.8, 9)))


SR = 48000


def tone(f, seconds=2):
    return np.sin(2 * np.pi * f * np.arange(int(SR * seconds)) / SR).astype("float32")


def level(x, f):
    return 20 * np.log10(abs(np.mean(x[:, 0] * np.exp(-2j * np.pi * f * np.arange(len(x)) / SR))) * 2 + 1e-9)


def test_hum_and_rumble_go_the_rest_stays():
    x = (.3 * tone(440) + .1 * tone(50) + .1 * tone(20))[:, None]
    y = clean.apply(x, SR, {"hum": 50, "highpass": 40})
    assert level(y, 50) < -45 and level(y, 20) < -30 and level(y, 440) == pytest.approx(level(x, 440), abs=.3)


@pytest.mark.parametrize("strength,least", [(.3, 8), (1, 20)])
def test_denoise(strength, least):
    rng = np.random.default_rng(0)
    x = rng.normal(0, .01, (SR * 4, 2)).astype("float32")
    x[SR:SR * 2] += .3 * tone(440, 1)[:, None]
    y = clean.apply(x, SR, {"denoise": strength}, x[SR * 3:])
    db = lambda a: 10 * np.log10((a ** 2).mean())
    assert y.shape == x.shape
    assert db(x[SR * 3:]) - db(y[SR * 3:]) > least
    assert db(y[SR + 5000:SR * 2 - 5000]) == pytest.approx(db(x[SR + 5000:SR * 2 - 5000]), abs=.5)


def test_trim_normalize_mono_fade():
    x = np.zeros((SR, 2), "float32")
    x[20000:30000] = .2
    y = clean.apply(x, SR, {"trim": True, "normalize": -6, "mono": True, "fade_in": 2, "fade_out": 5})
    assert y.shape[1] == 1 and 10000 <= len(y) <= 10000 + .036 * SR
    assert np.abs(y).max() == pytest.approx(10 ** (-6 / 20), abs=1e-3) and y[0] == 0 and y[-1] == 0


@pytest.mark.parametrize("n", [1, 5, 300, 3000])
def test_tiny_cuts_do_not_crash(n):
    x = np.random.default_rng(0).normal(0, .1, (n, 2)).astype("float32")
    y = clean.apply(x, SR, {"hum": 50, "highpass": 60, "denoise": .5, "trim": True, "normalize": -1, "fade_in": 2, "fade_out": 5}, x)
    assert np.isfinite(y).all()


def test_a_phrase_has_a_scale_and_a_note_has_a_pitch():
    riff = dsp.analyze(line([28 + d for d in dsp.SCALES["minor_pentatonic"]] + [40]))
    assert riff["key"]["root"] == "e" and riff["pitch"]["note"] is None
    note = dsp.analyze(pluck(37, 2) + noise(2))
    assert note["key"]["root"] is None and note["pitch"]["note"] == "c#"


def test_a_few_steady_bars_do_not_name_the_tempo_of_a_long_jam():
    x = noise(300)
    x[100 * 22050:130 * 22050] = drums(120, 30)
    r = dsp.analyze_stream([x])
    assert r["bpm"] is None and len(r["beats"]) > 30 and 95 < min(r["beats"]) and max(r["beats"]) < 145
