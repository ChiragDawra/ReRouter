"""The product layer: shared live reports, trip feedback, calibration, model status, health and metrics."""
import json
import subprocess
import sys

from conftest import ROOT, landmark

from roadnet import calibration as C
from roadnet.store import CONFIRM_EXTENDS, MAX_REPORTS_PER_CLIENT_HOUR, REPORT_TTL, Store


def _body(planner, **kw):
    b = {"origin": landmark(planner, "Chitkara University"), "destination": landmark(planner, "ISBT Sector 43"),
         "hour": 18, "day": 2, "weather": "Clear", "vehicle": "Car", "seed": 1}
    b.update(kw)
    return b


# ---------------------------------------------------------------- store
def test_reports_expire_merge_and_clear():
    st = Store(":memory:")
    r = st.add_report(7, "jam", road="Madhya Marg", client="a", now=1000)
    assert not r["merged"] and r["expires_in_min"] > 0
    again = st.add_report(7, "jam", client="b", now=1100)
    assert again["merged"] and again["id"] == r["id"] and again["confirms"] == 1
    st.add_report(7, "closed", client="b", now=1200)
    assert st.live_incidents(now=1300) == {"7": "closed"}          # a closure wins over a jam
    assert st.live_incidents(now=1000 + REPORT_TTL["closed"] + 1300) == {}   # both expired
    assert st.clear_report(r["id"])
    assert all(x["id"] != r["id"] for x in st.live_reports(now=1300))
    assert CONFIRM_EXTENDS > 0


def test_report_rate_limit():
    st = Store(":memory:")
    for i in range(MAX_REPORTS_PER_CLIENT_HOUR):
        st.add_report(i, "jam", client="spammer", now=5000 + i)
    try:
        st.add_report(999, "jam", client="spammer", now=5100)
        raise AssertionError("expected the rate limit")
    except PermissionError:
        pass


# ---------------------------------------------------------------- shared reports in the API
def test_shared_report_changes_everyones_route(client, planner, store):
    first = client.post("/api/v2/plan", json=_body(planner)).get_json()
    seg = first["routes"][0]["segments"][len(first["routes"][0]["segments"]) // 2]["seg"]
    r = client.post("/api/v2/reports", json={"seg": seg, "kind": "closed", "client": "phone-1"})
    assert r.status_code == 201 and r.get_json()["lat"]
    assert client.post("/api/v2/reports", json={"seg": seg, "kind": "closed", "client": "phone-2"}).status_code == 200
    live = client.get("/api/v2/reports").get_json()
    assert len(live["reports"]) == 1 and live["reports"][0]["confirms"] == 1

    after = client.post("/api/v2/plan", json=_body(planner)).get_json()   # another user, no incidents sent
    assert after["shared_reports"]["live"] == 1
    assert all(s["seg"] != seg for s in after["routes"][0]["segments"])
    ignored = client.post("/api/v2/plan", json=_body(planner, shared_reports=False)).get_json()
    assert any(s["seg"] == seg for s in ignored["routes"][0]["segments"])

    rid = live["reports"][0]["id"]
    assert client.post(f"/api/v2/reports/{rid}/clear").status_code == 200
    assert client.post(f"/api/v2/reports/{rid}/clear").status_code == 404
    assert client.get("/api/v2/reports").get_json()["reports"] == []


def test_report_validation(client, store):
    assert client.post("/api/v2/reports", json={"seg": 1, "kind": "meteor"}).status_code == 400
    assert client.post("/api/v2/reports", json={"seg": -4, "kind": "jam"}).status_code == 400
    assert client.post("/api/v2/reports", json={"kind": "jam"}).status_code == 400


# ---------------------------------------------------------------- trips, calibration, retrain
def test_trip_feedback_and_model_status(client, planner, store):
    ok = client.post("/api/v2/trips", json=_body(planner, predicted_min=20, actual_min=24, source="gps", km=9.1))
    assert ok.status_code == 201
    assert client.post("/api/v2/trips", json=_body(planner, predicted_min=20, actual_min=200)).status_code == 400
    assert client.post("/api/v2/trips", json=_body(planner, predicted_min=20, actual_min=21,
                                                   source="rumour")).status_code == 400
    m = client.get("/api/v2/model").get_json()
    assert m["trips"] == {"total": 1, "by_source": {"gps": 1}}
    assert m["calibration"]["active"] is False and "ce2" in m


def _trips(n, ratio_peak=1.3, ratio_off=1.0):
    out = []
    for i in range(n):
        h = [8, 9, 18, 13, 22][i % 5]
        pred = 20.0 + i % 7
        ratio = ratio_peak if h in (8, 9, 18) else ratio_off
        out.append({"id": i + 1, "hour": h, "predicted_min": pred, "actual_min": pred * ratio, "source": "gps"})
    return out


def test_fit_learns_peak_hours_and_shrinks():
    cal = C.fit(_trips(60), version=2)
    assert cal["version"] == 2 and cal["trips"] == 60
    assert cal["by_hour"]["18"] > 1.15 and cal["by_hour"]["13"] < cal["by_hour"]["18"]
    assert cal["mae_after_min"] < cal["mae_before_min"]
    assert cal["holdout"]["mae_after_min"] < cal["holdout"]["mae_before_min"]
    few = C.fit(_trips(3), version=1)                      # 3 trips should barely move anything
    assert abs(few["by_hour"]["18"] - 1) < abs(cal["by_hour"]["18"] - 1)
    assert all(C.CLIP[0] <= v <= C.CLIP[1] for v in cal["by_hour"].values())


def test_calibration_changes_predictions(client, planner, tmp_path):
    from roadnet.service import get_planner
    pl = get_planner()
    before = client.post("/api/v2/plan", json=_body(planner, shared_reports=False)).get_json()["routes"][0]["minutes"]
    path = tmp_path / "calibration.json"
    path.write_text(json.dumps({"version": 3, "trips": 50, "by_hour": {"18": 1.5}}))
    old = pl.calibration
    pl.calibration = C.Calibration(path)
    try:
        after = client.post("/api/v2/plan", json=_body(planner, shared_reports=False)).get_json()["routes"][0]["minutes"]
        dep = client.post("/api/v2/departure", json=_body(planner)).get_json()
        assert after > before * 1.3
        assert client.get("/api/v2/model").get_json()["calibration"]["version"] == 3
        assert dep["curve"][18] > dep["curve"][13]
    finally:
        pl.calibration = old


def test_retrain_script(tmp_path):
    db, out = tmp_path / "r.db", tmp_path / "calibration.json"
    st = Store(db)
    for t in _trips(40):
        st.add_trip(predicted_min=t["predicted_min"], actual_min=t["actual_min"], hour=t["hour"], day=2,
                    weather="Clear", vehicle="Car", source="gps")
    st.add_trip(predicted_min=10, actual_min=30, hour=3, day=2, weather="Clear", vehicle="Car", source="simulated")
    env = {"RER_DB": str(db), "RER_CALIBRATION": str(out), "PATH": "/usr/bin:/bin"}
    run = lambda *a: subprocess.run([sys.executable, str(ROOT / "scripts" / "retrain.py"), *a], env=env,
                                    capture_output=True, text=True)
    r = run()
    assert r.returncode == 0, r.stderr
    cal = json.loads(out.read_text())
    assert cal["version"] == 1 and cal["trips"] == 40          # simulated trip left out by default
    r = run()
    assert json.loads(out.read_text())["version"] == 2 and (tmp_path / "calibration.v1.json").exists()


# ---------------------------------------------------------------- ops
def test_health_metrics_and_ops(client, store):
    client.get("/api/v2/info")
    h = client.get("/healthz")
    assert h.status_code == 200 and h.get_json()["status"] == "ok" and h.get_json()["network_loaded"]
    m = client.get("/metrics")
    text = m.get_data(as_text=True)
    assert m.status_code == 200 and m.mimetype == "text/plain"
    assert 'rerouter_requests_total{endpoint="/api/v2/info",status="200"}' in text
    assert "rerouter_up 1" in text and "rerouter_reports_live 0" in text
    assert client.get("/api/v2/ops").get_json()["endpoints"]["/api/v2/info"]["requests"] >= 1
    assert b"ReRouter operations" in client.get("/ops").data
    assert "Server-Timing" in client.get("/api/v2/info").headers


def test_api_docs_cover_every_endpoint(client):
    from server import app
    spec = client.get("/api/openapi.json").get_json()
    documented = {p.replace("{", "<").replace("}", ">") for p in spec["paths"]}
    rules = {r.rule.replace("<int:", "<") for r in app.url_map.iter_rules() if r.rule.startswith("/api/v2/")}
    rules |= {"/healthz", "/metrics"}
    assert rules <= documented, sorted(rules - documented)
    assert b"ReRouter API" in client.get("/api/docs").data


def test_app_files_are_revalidated(client):
    for path in ("/", "/static/vendor/leaflet.js"):
        r = client.get(path)
        if r.status_code == 200:
            assert "no-cache" in r.headers.get("Cache-Control", ""), path
