"""Names, files and the web API, with real ffmpeg on small files in a temporary folder."""
import hashlib
import subprocess
import time

import numpy as np
import pytest
import soundfile as sf

from audio import drums
from samplelab import library, names, server, store

USE = {"number": True, "original": True, "bpm": True, "pitch": True, "scale": True, "variant": True}
HEAD = {"Origin": "http://127.0.0.1", "Host": "127.0.0.1"}


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "HOME", tmp_path)
    monkeypatch.setattr(store, "DATA", tmp_path / "data")
    monkeypatch.setattr(server, "DATA", tmp_path / "data")
    monkeypatch.setattr(server, "RENDERS", tmp_path / "data" / "renders")
    store.sources.clear()
    library._seen.clear()
    yield server.app.test_client()
    store.sources.clear()


def post(c, path, data=None, code=200, **kw):
    r = c.post("/api/" + path, json=data or {}, headers=HEAD, **kw)
    assert r.status_code == code, r.get_json()
    return r.get_json() if r.data else None


def recording(tmp_path, name="My Paper-Basket (1).m4a", seconds=6, sr=48000):
    wav = tmp_path / "in.wav"
    x = drums(120, seconds, sr)
    sf.write(wav, np.stack([x, x * .5], 1), sr, "PCM_24")
    (tmp_path / "rec").mkdir(exist_ok=True)
    out = tmp_path / "rec" / name
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(wav), "-c:a", "aac", "-b:a", "192k", str(out)], check=True)
    return out


def opened(c, path):
    post(c, "sources", {"paths": [str(path)]})
    for s in list(store.sources.values()):
        if s["state"] == "queued":
            store.prepare(s)
    return next(s for s in store.sources.values() if s["path"] == str(path.resolve()))


# ---------- names ----------

def test_the_example_name():
    assert names.build({"type": "kick", "original": "paperbasket", "pitch": "c#"}, USE, 3) == "003_kick_paperbasket_c#"


@pytest.mark.parametrize("raw,want", [
    ("My Paper-Basket (1)", "My_Paper_Basket_1"), ("Küche größe", "Kueche_groesse"), ("Příliš žluťoučký", "Prilis_zlutoucky"),
    ("a..b  c__d", "a_b_c_d"), ("../../evil", "evil"), ("c♯", "c#"), ("日本", ""), (None, "")])
def test_only_underscores(raw, want):
    assert names.clean(raw) == want


def test_every_suffix_follows_its_checkbox():
    p = {"type": "riff", "original": "jam 7", "name": "slow bit", "variant": "bass", "bpm": 91.6, "pitch": "e", "octave": 1,
         "root": "e", "scale": "minor_pentatonic"}
    assert names.build(p, USE | {"octave": True}, 12) == "012_riff_jam_7_slow_bit_bass_92bpm_e1_e_minor_pentatonic"
    assert names.build(p, {}, 12) == "riff_slow_bit"
    assert names.build({}, USE, 1200) == "1200" and names.build({}, {}) == "sample" and names.build({"name": "con"}, {}) == "con_"


# ---------- recordings ----------

def test_aac_to_named_sample(app, tmp_path):
    rec = recording(tmp_path)
    before = hashlib.sha1(rec.read_bytes()).hexdigest()
    s = opened(app, rec)
    assert s["state"] == "ready" and s["sr"] == 48000 and s["channels"] == 2 and s["bpm"] == pytest.approx(120, abs=.5)
    want = {"id": s["id"], "start": 1, "end": 1.5, "folder": "drums/My Kicks", "use": USE,
            "parts": {"type": "kick", "original": "My Paper-Basket (1)", "pitch": "c#", "bpm": None}}
    a, b = post(app, "save", want), post(app, "save", want | {"bits": 16, "rate": 44100, "clean": {"mono": True}})
    assert a["path"] == "drums/My_Kicks/001_kick_My_Paper_Basket_1_c#.wav" and b["path"].split("/")[-1].startswith("002_")
    i, j = (sf.info(library.resolve(x["path"])) for x in (a, b))
    assert (i.samplerate, i.frames, i.channels, i.subtype) == (48000, 24000, 2, "PCM_24")
    assert (j.samplerate, j.frames, j.channels, j.subtype) == (44100, 22050, 1, "PCM_16")
    x, _ = sf.read(library.resolve(a["path"]))
    full, _ = store.read(store.audio_path(s), 1, 1.5)
    assert np.allclose(x[2000:-2000], full[2000:-2000], atol=1e-6)      # the exact cut
    assert hashlib.sha1(rec.read_bytes()).hexdigest() == before


def test_folder_search_and_bad_files(app, tmp_path):
    rec = recording(tmp_path)
    (tmp_path / "rec" / "sub").mkdir()
    (tmp_path / "rec" / "sub" / "broken.mp4").write_bytes(b"not a video")
    (tmp_path / "rec" / "notes.txt").write_text("x")
    assert post(app, "sources", {"paths": [str(rec.parent)]})["added"] == 2
    assert post(app, "sources", {"paths": [str(rec.parent)]})["added"] == 0
    post(app, "sources", {"paths": [str(tmp_path / "nope")]}, 422)
    bad = next(s for s in store.sources.values() if s["name"] == "broken.mp4")
    with pytest.raises(server.media.MediaError):
        store.prepare(bad)
    assert app.get(f"/api/pcm?ref=s:{bad['id']}", headers=HEAD).status_code == 409


def test_peaks_match_the_audio_at_every_zoom(app, tmp_path):
    s = opened(app, recording(tmp_path))
    x, sr = sf.read(store.audio_path(s), dtype="int16", always_2d=True)
    for a, b, px in ((0, s["duration"], 500), (1, 1.2, 800), (2, 2.001, 400), (5.5, 7, 300)):
        p = np.frombuffer(app.get(f"/api/peaks?ref=s:{s['id']}&from={a}&to={b}&px={px}", headers=HEAD).data, "<i2").reshape(-1, 2)
        part = x[int(a * sr):int(b * sr)]
        assert len(p) == px and abs(int(p[:, 1].max()) - int(part.max())) < 400 and abs(int(p[:, 0].min()) - int(part.min())) < 400
        loud = p[:, 1].argmax() / px * (b - a) + a                     # the peak is drawn where it sounds
        assert abs(loud - (a + part.max(1).argmax() / sr)) < max(.012, 2 * (b - a) / px) or b - a > 1


def test_pcm_is_exact_and_removing_keeps_the_original(app, tmp_path):
    rec = recording(tmp_path)
    s = opened(app, rec)
    x, _ = sf.read(store.audio_path(s), dtype="int16", always_2d=True)
    got = np.frombuffer(app.get(f"/api/pcm?ref=s:{s['id']}&from=70000&count=5000", headers=HEAD).data, "<i2").reshape(-1, 2)
    assert np.array_equal(got, x[70000:75000])
    assert app.delete(f"/api/sources/{s['id']}", headers=HEAD).status_code == 204
    assert rec.exists() and not store.folder(s["id"]).exists()


def test_stems_become_recordings(app, tmp_path, monkeypatch):
    def fake(mix, out, stems, quality, progress, cancelled):
        x, sr = sf.read(mix, always_2d=True)
        for n in stems:
            sf.write(out / f"{n}.wav", x * .5, sr, "PCM_24")
        progress(1, 0)
    monkeypatch.setattr(server.sep, "separate", fake)
    monkeypatch.setattr(server.sep.net, "MODEL_FILE", tmp_path)
    s = opened(app, recording(tmp_path))
    post(app, "stems", {"id": s["id"], "start": 1, "end": 3, "stems": ["bass", "nonsense"]}, 202)
    jid, fn = server._heavy.get(timeout=1)
    fn(lambda *a: None, lambda: False)
    kids = {k["variant"]: k for k in store.sources.values() if k["parent"] == s["id"]}
    assert set(kids) == {"bass", "rest"} and kids["bass"]["offset"] == 1 and sf.info(kids["bass"]["path"]).duration == pytest.approx(2, abs=.01)
    path = kids["bass"]["path"]
    store.remove(kids["bass"]["id"])
    assert not store.Path(path).exists() and s["id"] in store.sources
    store.remove(s["id"])
    assert not store.sources


# ---------- the sample folder ----------

def sample(c, tmp_path, **kw):
    s = next(iter(store.sources.values()), None) or opened(c, recording(tmp_path))
    return post(c, "save", {"id": s["id"], "start": 0, "end": .3, "use": USE, "parts": {"original": "x"}} | kw)["path"]


def test_numbers_move_and_rename(app, tmp_path):
    a, b = sample(app, tmp_path), sample(app, tmp_path, folder="kicks")
    assert (a, b) == ("001_x.wav", "kicks/002_x.wav")
    assert post(app, "library/move", {"paths": [a], "folder": "kicks"})["paths"] == ["kicks/001_x.wav"]
    assert sample(app, tmp_path) == "003_x.wav"
    post(app, "settings", {"numbering": "folder"})
    assert sample(app, tmp_path, folder="snares") == "snares/001_x.wav"
    new = post(app, "library/rename", {"path": b, "parts": {"type": "kick", "original": "x", "bpm": 90, "pitch": "a"}, "use": USE})["path"]
    assert new == "kicks/002_kick_x_90bpm_a.wav"
    f = next(f for f in app.get("/api/library", headers=HEAD).get_json()["files"] if f["path"] == new)
    assert f["meta"]["parts"]["bpm"] == 90 and f["meta"]["source"].endswith(".m4a") and f["number"] == 2
    assert sf.info(library.resolve(new)).frames == 14400


def test_nothing_is_ever_overwritten(app, tmp_path):
    no = {"use": {"original": True}}
    a, b = sample(app, tmp_path, **no), sample(app, tmp_path, folder="k", **no)
    s = next(iter(store.sources.values()))
    post(app, "save", {"id": s["id"], "end": .2, "parts": {"original": "X"}} | no, 422)
    post(app, "library/move", {"paths": [a], "folder": "k"}, 422)
    c = sample(app, tmp_path, parts={"original": "y"}, **no)
    post(app, "library/rename", {"path": c, "name": "x"}, 422)
    assert {f["path"] for f in library.listing()["files"]} == {a, b, c}
    assert not list(library.root().rglob("*.part"))


def test_foreign_files_keep_their_content(app, tmp_path):
    library.root().mkdir(exist_ok=True)
    p = library.root() / "Old Snare.wav"
    sf.write(p, np.zeros((100, 1)), 44100)
    data = p.read_bytes()
    new = post(app, "library/rename", {"path": p.name, "parts": {"type": "snare", "original": "Old Snare"}, "use": USE})["path"]
    assert new == "001_snare_Old_Snare.wav" and library.resolve(new).read_bytes() == data


def test_delete_goes_to_the_recycle_bin(app, tmp_path, monkeypatch):
    binned = []
    monkeypatch.setattr(library, "send2trash", binned.append)
    a = sample(app, tmp_path, folder="k")
    post(app, "library/trash", {"paths": ["k"]}, 422)
    post(app, "library/trash", {"paths": [""]}, 422)
    post(app, "library/trash", {"paths": [a]}, 204)
    assert binned == [str(library.resolve(a))]


@pytest.mark.parametrize("path", ["../in.wav", "..\\in.wav", "C:/Windows/win.ini", "/Windows/win.ini"])
def test_no_way_out_of_the_sample_folder(app, tmp_path, path):
    (tmp_path / "in.wav").write_bytes(b"x")
    post(app, "library/rename", {"path": path, "name": "y"}, 422)
    post(app, "library/trash", {"paths": [path]}, 422)
    assert app.get("/api/pcm", query_string={"ref": "l:" + path}, headers=HEAD).status_code == 422
    assert (tmp_path / "in.wav").exists()


def test_other_websites_are_refused(app):
    assert app.post("/api/library/folder", json={"name": "x"}, headers={"Host": "127.0.0.1", "Origin": "http://evil.test"}).status_code == 403
    assert app.get("/api/state", headers={"Host": "evil.test"}).status_code == 403


def test_limits(app, tmp_path):
    s = opened(app, recording(tmp_path))
    post(app, "render", {"id": s["id"], "start": 2, "end": 2}, 400)
    r = post(app, "render", {"id": s["id"], "start": 1, "end": 2, "clean": {"denoise": .5, "normalize": -1}})
    assert r["duration"] == pytest.approx(1) and r["peak"] == pytest.approx(10 ** (-1 / 20), abs=.002)
    assert app.get("/api/info", query_string={"ref": r["ref"]}, headers=HEAD).get_json()["frames"] == 48000


def test_the_refresh_carries_everything_the_editor_needs(app, tmp_path):
    s = opened(app, recording(tmp_path))
    item = app.get("/api/state", headers=HEAD).get_json()["sources"][0]
    assert {k: item[k] for k in ("frames", "sr", "channels", "duration")} == {k: s[k] for k in ("frames", "sr", "channels", "duration")}
