"""Fast tests. The network is replaced by a stub, so no model file is needed."""
import numpy as np
import pytest
import soundfile as sf
import torch

from stemsplit import separate as sep, server
from stemsplit.instruments import FAMILIES, STEMS, parse, without_overlaps

SR = sep.SR


class Stub:
    """Every stem is the mix at half volume."""
    window = torch.hann_window(2048)

    def stft(self, a): return torch.stft(a, 2048, 512, window=self.window, return_complex=True)
    def features(self, spec): return spec
    def masked(self, f, spec, i): return spec * 0.5
    def istft(self, s, n): return torch.istft(s, 2048, 512, window=self.window, length=n)


@pytest.fixture(autouse=True)
def stub(monkeypatch):
    monkeypatch.setattr(sep, "get_model", Stub)


def write(path, seconds):
    x = np.random.default_rng(0).normal(0, 0.1, (int(seconds * SR), 2)).astype("float32")
    sf.write(path, x, SR, "PCM_24")
    return x


def test_every_stem_is_listed_once():
    listed = [s for _, ss in FAMILIES for s in ss]
    assert sorted(listed) == sorted(STEMS) and len(STEMS) == 53


def test_parse_names():
    assert parse(["Flute", "hi-hat", "vocals", "flute"]) == ["flute", "hh", "vocal"]
    with pytest.raises(ValueError):
        parse(["kazoo"])


def test_overlapping_groups_are_not_subtracted_twice():
    assert without_overlaps(["flute", "woodwind", "piano"]) == ["woodwind", "piano"]


@pytest.mark.parametrize("quality", ["fast", "best"])
@pytest.mark.parametrize("seconds", [0.02, 0.5, 9.5, 10, 10.5, 19, 33.3])
def test_chunks_join_without_seams(tmp_path, quality, seconds):
    x = write(tmp_path / "mix.wav", seconds)
    sep.separate(tmp_path / "mix.wav", tmp_path / "o", ["flute"], quality)
    y, _ = sf.read(tmp_path / "o" / "flute.wav", dtype="float32")
    assert y.shape == x.shape
    assert np.abs(y - x / 2).max() < 1e-4


def test_rest_plus_stems_is_the_original(tmp_path):
    x = write(tmp_path / "mix.wav", 3)
    sep.separate(tmp_path / "mix.wav", tmp_path, ["flute"])
    sep.write_rest(tmp_path / "mix.wav", tmp_path, ["flute"])
    total = sf.read(tmp_path / "flute.wav")[0] + sf.read(tmp_path / "rest.wav")[0]
    assert np.abs(total - x).max() < 1e-5


def test_detection_ignores_a_second_claim_on_the_same_sound():
    a, b = torch.zeros(2, 9, 9, dtype=torch.cfloat), torch.zeros(2, 9, 9, dtype=torch.cfloat)
    a[:, :4], b[:, 5:] = 1, 0.5
    parts = {"flute": a, "harmonica": a * 0.8, "piano": b, "tuba": b * 0}
    assert [s for s, _ in sep._explain(a + b, parts)] == ["flute", "piano"]


def test_cancel_leaves_no_files(tmp_path):
    write(tmp_path / "mix.wav", 1)
    with pytest.raises(sep.Cancelled):
        sep.separate(tmp_path / "mix.wav", tmp_path / "o", ["flute"], cancelled=lambda: True)
    assert not list((tmp_path / "o").iterdir())


def test_server_refuses_other_sites(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "LIBRARY", tmp_path)
    c = server.app.test_client()
    assert c.get("/api/projects", headers={"Host": "evil.example"}).status_code == 403
    assert c.post("/api/projects?name=a.mp4", headers={"Origin": "http://evil.example"}).status_code == 403
    assert c.get("/api/projects/..%2f..%2fx").status_code == 404
    r = c.post("/api/projects?name=a.mp4", data=b"not a video", headers={"Origin": "http://localhost"})
    assert r.status_code == 422 and not list(tmp_path.iterdir())
