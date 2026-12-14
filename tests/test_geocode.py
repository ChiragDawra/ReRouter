"""Online place search: parsing, region filter, cache and graceful failure (no network used)."""
import os

from roadnet import geocode

BBOX = (30.45, 76.56, 30.80, 76.93)
SAMPLE = [
    {"lat": "30.7333", "lon": "76.7794", "name": "Sector 17 Plaza", "type": "marketplace",
     "address": {"suburb": "Sector 17", "city": "Chandigarh"}},
    {"lat": "30.7333", "lon": "76.7794", "name": "Sector 17 Plaza", "type": "marketplace", "address": {}},  # duplicate
    {"lat": "28.61", "lon": "77.20", "name": "Outside the box", "type": "city", "address": {}},
    {"lat": "30.52", "lon": "76.65", "name": "", "type": "house",
     "address": {"house_number": "12", "road": "Rajpura Road", "town": "Rajpura"}},
]


def test_search_parses_filters_and_caches(monkeypatch):
    monkeypatch.setenv("RER_ONLINE_SEARCH", "1")
    calls = []

    def fake(url):
        calls.append(url)
        return SAMPLE

    out = geocode.search("sector 17 plaza", BBOX, fetch=fake)
    assert out["available"] and out["source"].startswith("OpenStreetMap")
    names = [r["name"] for r in out["results"]]
    assert names == ["Sector 17 Plaza", "12 Rajpura Road"]
    assert out["results"][0]["area"] == "Sector 17, Chandigarh"
    assert "bounded=1" in calls[0] and "viewbox=76.56" in calls[0]
    geocode.search("sector 17 plaza", BBOX, fetch=fake)
    assert len(calls) == 1          # second call served from cache


def test_search_fails_softly(monkeypatch):
    monkeypatch.setenv("RER_ONLINE_SEARCH", "1")

    def boom(url):
        raise TimeoutError()

    out = geocode.search("hotel mountview", BBOX, fetch=boom)
    assert out == {"available": False, "reason": "TimeoutError", "results": []}
    assert geocode.search("ab", BBOX, fetch=boom)["results"] == []


def test_endpoint_respects_switch(client):
    assert os.environ["RER_ONLINE_SEARCH"] == "0"
    r = client.get("/api/v2/geocode?q=elante")
    assert r.status_code == 200
    assert r.get_json() == {"available": False, "reason": "disabled", "results": []}
