"""The pages are served, and every element the scripts look up exists in the page."""
import re
from pathlib import Path

from conftest import landmark

STATIC = Path(__file__).resolve().parents[1] / "app" / "static"


def ids_used(js: str):
    return set(re.findall(r'\$\("#([A-Za-z][\w-]*)"\)', js))


def ids_defined(html: str):
    return set(re.findall(r'id="([\w-]+)"', html))


def test_pro_page_is_home_and_dashboard_kept(client):
    home = client.get("/")
    assert home.status_code == 200 and b"/static/pro/app.js" in home.data
    dash = client.get("/dashboard")
    assert dash.status_code == 200 and b"/static/pro/app.js" not in dash.data
    for path in ("/static/pro/app.js", "/static/pro/app.css", "/static/vendor/leaflet.js", "/static/vendor/chart.umd.min.js"):
        assert client.get(path).status_code == 200, path


def test_pro_script_only_uses_elements_in_the_page():
    js = (STATIC / "pro" / "app.js").read_text()
    html = (STATIC / "pro" / "index.html").read_text()
    created_by_script = {"plan-best", "anim-search", "weather-label"}
    missing = ids_used(js) - ids_defined(html) - created_by_script
    assert not missing, f"app.js looks up ids that index.html lacks: {sorted(missing)}"


def test_pro_ui_call_sequence(client, planner):
    """The calls app.js makes, in order, with the same shapes it sends."""
    info = client.get("/api/v2/info").get_json()
    assert info["landmarks"] and info["region"]["timezone"]
    main = client.get("/api/v2/network/main").get_json()
    cond = {"hour": 18, "minute": 30, "day": 4, "weather": "Rain", "vehicle": "Two-wheeler", "seed": 3, "incidents": {}}
    tr = client.post("/api/v2/network/traffic", json=cond).get_json()
    assert len(tr["levels"]) == len(main["ids"])

    a, b = landmark(planner, "Chitkara University"), landmark(planner, "ISBT Sector 43")
    near = client.get(f"/api/v2/nearest?lat={a['lat']}&lon={a['lon']}").get_json()
    assert near["name"]
    hits = client.get("/api/v2/search?q=elan&limit=8").get_json()
    assert hits and hits[0]["name"] == "Elante Mall"

    body = {**cond, "origin": a, "destination": b}
    plan = client.post("/api/v2/plan", json=body).get_json()
    fastest = plan["routes"][0]
    seg = fastest["segments"][len(fastest["segments"]) // 2]["seg"]

    s = client.post(f"/api/v2/segment/{seg}", json=cond).get_json()
    assert s["open"] and s["coords"]
    # the script sends incident keys as strings
    jammed = client.post("/api/v2/plan", json={**body, "incidents": {str(seg): "jam"}}).get_json()
    assert jammed["routes"][0]["minutes"] >= fastest["minutes"] - 1e-9
    closed = client.post("/api/v2/plan", json={**body, "incidents": {str(seg): "closed"}}).get_json()
    assert all(x["seg"] != seg for r in closed.get("routes", []) for x in r["segments"])

    dep = client.post("/api/v2/departure", json={**body, "before": 1, "after": 3}).get_json()
    assert len(dep["curve"]) == 24 and dep["best"]
    ex = client.post("/api/v2/explain", json=body).get_json()
    assert ex["agree"] and ex["roads"]
