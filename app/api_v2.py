"""/api/v2: routing on the real road network. Registered by app/server.py."""

from __future__ import annotations

from flask import Blueprint, jsonify, request

from roadnet import geocode
from roadnet.service import NetworkMissing, get_planner
from roadnet.store import REPORT_TTL, get_store
from roadnet.traffic import WEATHERS

bp = Blueprint("v2", __name__, url_prefix="/api/v2")
VEHICLE_CHOICES = ["Car", "Two-wheeler", "Bike", "Bus"]
INCIDENT_KINDS = {"closed", "jam", "Low", "Medium", "High"}


class BadRequest(ValueError):
    pass


@bp.errorhandler(BadRequest)
def _bad(err):
    return jsonify({"error": str(err)}), 400


@bp.errorhandler(NetworkMissing)
def _missing(err):
    return jsonify({"error": str(err), "network_missing": True}), 503


def _body():
    return request.get_json(silent=True) or {}


def _num(b, key, default, lo, hi, cast=float):
    try:
        v = cast(b.get(key, default))
    except (TypeError, ValueError):
        raise BadRequest(f"'{key}' must be a number")
    if not lo <= v <= hi:
        raise BadRequest(f"'{key}' must be between {lo} and {hi}")
    return v


def _point(b, key):
    p = b.get(key)
    if not isinstance(p, dict):
        raise BadRequest(f"'{key}' must be an object with lat and lon")
    planner = get_planner()
    s, w, n, e = planner.g.bbox
    lat = _num(p, "lat", None, s - 0.05, n + 0.05)
    lon = _num(p, "lon", None, w - 0.05, e + 0.05)
    return {"lat": lat, "lon": lon}


def _conditions(b):
    weather = b.get("weather", "Clear")
    if weather not in WEATHERS:
        raise BadRequest(f"'weather' must be one of {WEATHERS}")
    vehicle = b.get("vehicle", "Car")
    if vehicle not in VEHICLE_CHOICES:
        raise BadRequest(f"'vehicle' must be one of {VEHICLE_CHOICES}")
    inc = b.get("incidents") or {}
    if not isinstance(inc, dict) or len(inc) > 500:
        raise BadRequest("'incidents' must be an object {segment_id: kind}")
    clean = {}
    for k, v in inc.items():
        if v not in INCIDENT_KINDS:
            raise BadRequest(f"incident kind must be one of {sorted(INCIDENT_KINDS)}")
        try:
            clean[str(int(k))] = v
        except ValueError:
            raise BadRequest("incident keys must be segment ids")
    if b.get("shared_reports", True):
        clean = {**get_store().live_incidents(), **clean}   # drivers' live reports, then this request's own
    return {
        "hour": _num(b, "hour", 9, 0, 23, int), "minute": _num(b, "minute", 0, 0, 59, int),
        "day": _num(b, "day", 2, 0, 6, int), "weather": weather, "vehicle": vehicle,
        "seed": _num(b, "seed", 1, 0, 100000, int), "incidents": clean,
    }


def _trip(b):
    return {**_conditions(b), "origin": _point(b, "origin"), "destination": _point(b, "destination")}


@bp.get("/info")
def info():
    return jsonify(get_planner().info())


@bp.get("/weather")
def weather():
    return jsonify(get_planner().weather())


@bp.get("/search")
def search():
    q = request.args.get("q", "")[:80]
    return jsonify(get_planner().search(q, limit=int(request.args.get("limit", 8))))


@bp.get("/geocode")
def geocode_search():
    """Online place search (Nominatim), limited to the loaded region. Call on demand, not per keystroke."""
    q = request.args.get("q", "")[:100]
    limit = _num({"l": request.args.get("limit", 6)}, "l", 6, 1, 10, int)
    return jsonify(geocode.search(q, get_planner().g.bbox, limit=limit))


@bp.get("/nearest")
def nearest():
    b = {"p": {"lat": request.args.get("lat"), "lon": request.args.get("lon")}}
    pt = _point(b, "p")
    pl = get_planner()
    snap = pl.snap(**pt)
    seg_names = [pl.g.seg_name_str(int(pl.g.e_seg[e])) for e in pl.g.out_edges(snap["node"])]
    name = next((n for n in seg_names if n), "")
    area = pl._area_of(pt["lat"], pt["lon"])
    return jsonify({**snap, "name": name or "Dropped pin", "area": area})


@bp.post("/plan")
def plan():
    t = _trip(_body())
    out = get_planner().plan(t)
    live = get_store().live_incidents()
    out["shared_reports"] = {
        "live": len(live),
        "on_route": {r["id"]: sum(1 for s in r.get("segments", []) if str(s.get("seg")) in live)
                     for r in out.get("routes", [])},
    }
    return jsonify(out)


@bp.post("/departure")
def departure():
    b = _body()
    t = _trip(b)
    t["before"] = _num(b, "before", 1, 0, 6, int)
    t["after"] = _num(b, "after", 3, 0, 8, int)
    return jsonify(get_planner().departure(t))


@bp.post("/explain")
def explain():
    return jsonify(get_planner().explain(_trip(_body())))


@bp.get("/external/providers")
def external_providers():
    from roadnet import external
    return jsonify(external.available())


@bp.post("/external")
def external_route():
    b = _body()
    provider = b.get("provider", "auto")
    if provider not in ("auto", "osrm", "tomtom"):
        raise BadRequest("'provider' must be auto, osrm or tomtom")
    return jsonify(get_planner().compare_external(_trip(b), provider, now=bool(b.get("now", True))))


@bp.get("/network/main")
def network_main():
    return jsonify(get_planner().main_geometry())


@bp.get("/network/basemap")
def network_basemap():
    return jsonify(get_planner().basemap())


@bp.post("/network/traffic")
def network_traffic():
    return jsonify(get_planner().main_traffic(_conditions(_body())))


@bp.post("/segment/<int:seg>")
def segment(seg):
    pl = get_planner()
    if not 0 <= seg < pl.g.n_seg:
        raise BadRequest("unknown segment")
    return jsonify(pl.segment(seg, _conditions(_body())))


# ---------------------------------------------------------------- shared live reports
@bp.get("/reports")
def reports():
    st = get_store()
    return jsonify({"reports": st.live_reports(), "version": st.version})


@bp.post("/reports")
def add_report():
    b = _body()
    pl = get_planner()
    seg = _num(b, "seg", None, 0, pl.g.n_seg - 1, int)
    kind = b.get("kind")
    if kind not in REPORT_TTL:
        raise BadRequest(f"'kind' must be one of {sorted(REPORT_TTL)}")
    client = str(b.get("client", ""))[:64] or request.remote_addr or ""
    try:
        r = get_store().add_report(seg, kind, client=client, **pl.segment_point(seg))
    except PermissionError as err:
        return jsonify({"error": str(err)}), 429
    return jsonify(r), 200 if r["merged"] else 201


@bp.post("/reports/<int:rid>/clear")
def clear_report(rid):
    if not get_store().clear_report(rid):
        return jsonify({"error": "No live report with that id"}), 404
    return jsonify({"cleared": rid})


# ---------------------------------------------------------------- learning from finished trips
TRIP_SOURCES = ("gps", "simulated", "manual")


@bp.post("/trips")
def add_trip():
    b = _body()
    source = b.get("source", "gps")
    if source not in TRIP_SOURCES:
        raise BadRequest(f"'source' must be one of {TRIP_SOURCES}")
    c = _conditions({**b, "shared_reports": False})
    predicted = _num(b, "predicted_min", None, 0.5, 600)
    actual = _num(b, "actual_min", None, 0.5, 600)
    if not 0.2 <= actual / predicted <= 5:
        raise BadRequest("actual_min is too far from predicted_min to be the same trip")
    segs = b.get("segs") or []
    if not isinstance(segs, list) or len(segs) > 5000:
        raise BadRequest("'segs' must be a list of segment ids")
    tid = get_store().add_trip(predicted_min=predicted, actual_min=actual, hour=c["hour"], day=c["day"],
                               weather=c["weather"], vehicle=c["vehicle"], km=b.get("km"), source=source,
                               segs=[int(x) for x in segs[:5000] if str(x).isdigit()])
    return jsonify({"id": tid}), 201


@bp.get("/model")
def model():
    pl = get_planner()
    info = pl.info()
    st = get_store()
    trips = st.trips(limit=100000)
    by_source = {}
    for t in trips:
        by_source[t["source"]] = by_source.get(t["source"], 0) + 1
    return jsonify({"ce2": info["model"], "calibration": pl.calibration.summary(),
                    "trips": {"total": len(trips), "by_source": by_source}})
