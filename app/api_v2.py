"""/api/v2: routing on the real road network. Registered by app/server.py."""

from __future__ import annotations

from flask import Blueprint, jsonify, request

from roadnet.service import NetworkMissing, get_planner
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
    return jsonify(get_planner().plan(_trip(_body())))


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
