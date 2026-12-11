"""HTTP API smoke tests (Flask test client, synthetic town)."""
from conftest import landmark


def _trip(planner, **kw):
    body = {"origin": landmark(planner, "Chitkara University"), "destination": landmark(planner, "Elante Mall"),
            "hour": 9, "day": 1, "weather": "Clear", "vehicle": "Two-wheeler", "seed": 3}
    body.update(kw)
    return body


def test_info(client):
    r = client.get("/api/v2/info")
    assert r.status_code == 200
    j = r.get_json()
    assert j["network"]["junctions"] > 50
    assert {l["short"] for l in j["landmarks"]} >= {"Chitkara University", "ISBT Sector 43"}
    assert "Nowhere Place" not in {l["short"] for l in j["landmarks"]}


def test_search(client):
    j = client.get("/api/v2/search?q=elan").get_json()
    assert j and j[0]["name"] == "Elante Mall" and j[0]["label"] == "Mall"
    assert client.get("/api/v2/search?q=madhya").get_json()[0]["label"] == "Road"
    assert client.get("/api/v2/search?q=x").get_json() == []


def test_plan_and_departure(client, planner):
    r = client.post("/api/v2/plan", json=_trip(planner))
    assert r.status_code == 200
    j = r.get_json()
    assert j["routes"][0]["id"] == "fastest" and j["routes"][0]["steps"]
    d = client.post("/api/v2/departure", json=_trip(planner)).get_json()
    assert len(d["curve"]) == 24 and d["best"]["minutes"] <= d["desired"]["minutes"]


def test_explain(client, planner):
    j = client.post("/api/v2/explain", json=_trip(planner)).get_json()
    assert j["agree"] and j["astar"]["settled"] <= j["dijkstra"]["settled"]


def test_network_layers(client, planner):
    geo = client.get("/api/v2/network/main").get_json()
    tr = client.post("/api/v2/network/traffic", json={"hour": 18, "weather": "Fog", "seed": 2}).get_json()
    assert len(tr["levels"]) == len(geo["ids"])
    seg = geo["ids"][0]
    s = client.post(f"/api/v2/segment/{seg}", json={"hour": 18, "weather": "Fog", "seed": 2,
                                                       "incidents": {str(seg): "closed"}}).get_json()
    assert s["open"] is False and s["incident"] == "closed"


def test_bad_input_is_rejected(client, planner):
    assert client.post("/api/v2/plan", json=_trip(planner, weather="Snow")).status_code == 400
    assert client.post("/api/v2/plan", json=_trip(planner, hour=30)).status_code == 400
    assert client.post("/api/v2/plan", json=_trip(planner, origin={"lat": 10, "lon": 10})).status_code == 400
    assert client.post("/api/v2/plan", json=_trip(planner, incidents={"1": "explode"})).status_code == 400


def test_old_zone_api_still_works(client):
    assert client.get("/api/meta").status_code == 200
    assert client.post("/api/route", json={"src": 1, "dst": 7}).get_json()["fastest"]["path"]
