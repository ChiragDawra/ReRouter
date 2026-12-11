"""Comparison with an outside router (OSRM / TomTom), with the outside service mocked."""
import pytest

from conftest import trip
from roadnet import external as X
from roadnet import router as R


def _our_coords(planner, p):
    g = planner.g
    o, d = planner.snap(**p["origin"]), planner.snap(**p["destination"])
    _, _, secs, open_edge = planner._conditions(p)
    path, _ = R.scipy_path(g, secs, o["node"], d["node"], open_edge)
    return [[float(g.lat[n]), float(g.lon[n])] for n in path], path


def _fake(coords, minutes=11.0, km=None, traffic=False):
    def route(provider, o, d, *, vehicle="Car", depart=None):
        dist = sum(R.haversine_m(a[0], a[1], b[0], b[1]) for a, b in zip(coords, coords[1:])) / 1000
        return {"minutes": minutes, "km": km or dist, "coords": coords, "traffic_aware": traffic,
                "free_flow_minutes": minutes, "traffic_delay_minutes": 2.0 if traffic else None}
    return route


def test_match_path_recovers_our_own_route(planner):
    coords, path = _our_coords(planner, trip(planner))
    edges = planner.match_path(coords)
    got = {int(planner.g.e_from[e]) for e in edges} | {int(planner.g.e_to[e]) for e in edges}
    assert len(set(path) & got) / len(set(path)) > 0.9


def test_same_route_compares_as_equal(planner, monkeypatch):
    p = trip(planner)
    coords, _ = _our_coords(planner, p)
    monkeypatch.setattr(X, "route", _fake(coords))
    c = planner.compare_external(p, provider="osrm")
    assert c["available"] and c["on_our_model"]["fair"]
    assert c["same_roads_share"] > 0.9
    assert abs(c["on_our_model"]["minutes"] - c["rerouter"]["minutes"]) < 1.0
    assert "assuming empty roads" in c["summary"][0]
    assert any("about as long" in s for s in c["summary"])


def test_closed_road_on_their_route_is_flagged(planner, monkeypatch):
    p = trip(planner)
    coords, path = _our_coords(planner, p)
    mid = R.path_edges(planner.g, path)[len(path) // 2]
    p["incidents"] = {str(int(planner.g.e_seg[mid])): "closed"}
    monkeypatch.setattr(X, "route", _fake(coords))
    c = planner.compare_external(p, provider="osrm")
    assert c["on_our_model"]["uses_closed"]
    assert any("road you closed" in s for s in c["summary"])


def test_unreachable_and_missing_key(planner, monkeypatch):
    def boom(*a, **k):
        raise OSError("offline")
    monkeypatch.setattr(X, "route", boom)
    c = planner.compare_external(trip(planner), provider="osrm")
    assert c["available"] is False and "could not be reached" in c["reason"]
    monkeypatch.delenv("TOMTOM_API_KEY", raising=False)
    monkeypatch.undo()
    monkeypatch.delenv("TOMTOM_API_KEY", raising=False)
    c = planner.compare_external(trip(planner), provider="tomtom")
    assert c["available"] is False and c["setup"]
    with pytest.raises(ValueError):
        planner.compare_external(trip(planner), provider="google")


def test_parsers_and_departure():
    o = X.parse_osrm({"code": "Ok", "routes": [{"duration": 600, "distance": 5000,
                                               "geometry": {"coordinates": [[76.7, 30.7], [76.8, 30.8]]}}]})
    assert o["minutes"] == 10 and o["coords"][0] == [30.7, 76.7]
    t = X.parse_tomtom({"routes": [{"summary": {"travelTimeInSeconds": 900, "lengthInMeters": 7000,
                                                "trafficDelayInSeconds": 120, "noTrafficTravelTimeInSeconds": 780},
                                    "legs": [{"points": [{"latitude": 30.7, "longitude": 76.7}]}]}]})
    assert t["minutes"] == 15 and t["traffic_delay_minutes"] == 2 and t["free_flow_minutes"] == 13
    from datetime import datetime, timezone
    now = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)   # Friday 17:30 in India
    assert X.next_departure(4, 18, 0, now=now).startswith("2026-12-11T18:00:00+05:30")
    assert X.next_departure(4, 9, 0, now=now).startswith("2026-12-18T09:00")


def test_api_endpoints(client, planner, monkeypatch):
    j = client.get("/api/v2/external/providers").get_json()
    assert j["osrm"]["ready"] and "tomtom" in j
    p = trip(planner)
    coords, _ = _our_coords(planner, p)
    monkeypatch.setattr(X, "route", _fake(coords, traffic=True))
    r = client.post("/api/v2/external", json={**p, "provider": "osrm", "now": False})
    assert r.status_code == 200
    c = r.get_json()
    assert c["available"] and c["depart"] != "now" and c["theirs"]["coords"]
    assert client.post("/api/v2/external", json={**p, "provider": "nope"}).status_code == 400
