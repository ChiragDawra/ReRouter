"""The Overpass download: retries, readable errors, tiling and merging (no network needed)."""
import io
import json
import sys
import urllib.error
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from roadnet import osm  # noqa: E402


class FakeResp(io.BytesIO):
    def __init__(self, body, status=200):
        super().__init__(body)
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def fake_urlopen(answers, seen):
    def _open(req, timeout=None):
        seen.append((req.full_url, req.get_method(), req.get_header("User-agent"), req.data))
        ans = answers.pop(0)
        if isinstance(ans, Exception):
            raise ans
        return FakeResp(*ans)
    return _open


def test_retries_past_html_error_and_logs_it(monkeypatch):
    seen, logs = [], []
    ok = json.dumps({"elements": [{"type": "way", "id": 1}]}).encode()
    answers = [(b"<html><body>The server is probably too busy</body></html>", 200), (ok, 200)]
    monkeypatch.setattr(osm.urllib.request, "urlopen", fake_urlopen(answers, seen))
    out = osm.overpass_query("[out:json];", urls=["https://a.example/api"], log=logs.append, sleep=lambda s: None)
    assert out["elements"][0]["id"] == 1
    assert len(seen) == 2
    url, method, ua, data = seen[0]
    assert method == "POST" and data.startswith(b"data=") and "ReRouter" in ua
    assert "HTTP 200" in logs[0] and "too busy" in logs[0]


def test_429_backs_off_then_next_mirror(monkeypatch):
    seen, sleeps = [], []
    busy = urllib.error.HTTPError("u", 429, "Too Many Requests", {}, io.BytesIO(b"rate limited"))
    ok = json.dumps({"elements": []}).encode()
    answers = [busy, busy, (ok, 200)]
    monkeypatch.setattr(osm.urllib.request, "urlopen", fake_urlopen(answers, seen))
    osm.overpass_query("q", urls=["https://a.example", "https://b.example"], attempts=2,
                       log=lambda m: None, sleep=sleeps.append)
    assert sleeps == [10, 20]
    assert seen[-1][0] == "https://b.example"


def test_every_mirror_failing_names_each_answer(monkeypatch):
    answers = [OSError("no route"), (b"", 504)]
    monkeypatch.setattr(osm.urllib.request, "urlopen", fake_urlopen(answers, []))
    with pytest.raises(osm.OverpassError) as err:
        osm.overpass_query("q", urls=["https://a.example", "https://b.example"], attempts=1,
                           log=lambda m: None, sleep=lambda s: None)
    msg = str(err.value)
    assert "a.example: OSError: no route" in msg and "b.example: HTTP 504" in msg


def test_split_bbox_covers_the_box():
    tiles = osm.split_bbox((30.60, 76.65, 30.82, 76.90), 0.12)
    assert len(tiles) == 2 * 3
    assert min(t[0] for t in tiles) == 30.60 and max(t[2] for t in tiles) == 30.82
    assert min(t[1] for t in tiles) == 76.65 and max(t[3] for t in tiles) == 76.90


def test_download_tiled_merges_duplicates_and_resumes(monkeypatch, tmp_path):
    calls = []

    def fake_query(q, **kw):
        calls.append(q)
        return {"elements": [{"type": "way", "id": 7}, {"type": "way", "id": len(calls) + 100}]}

    monkeypatch.setattr(osm, "overpass_query", fake_query)
    box = (30.0, 76.0, 30.2, 76.1)
    out = osm.download_tiled(lambda b: f"q{b}", box, tmp_path, "t", 0.1, log=lambda m: None)
    ids = sorted(e["id"] for e in out["elements"])
    assert ids == [7, 101, 102]          # way 7 crossed both tiles but is kept once
    again = osm.download_tiled(lambda b: f"q{b}", box, tmp_path, "t", 0.1, log=lambda m: None)
    assert len(calls) == 2 and len(again["elements"]) == 3   # second run read the saved tiles
