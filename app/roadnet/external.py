"""Routes from outside routing services, to compare with ReRouter's own route.

Two providers, both called from the Flask server (so no key ever reaches the browser):

* OSRM public demo server (router.project-osrm.org) - free, no key, OpenStreetMap roads, no traffic.
  Fine for a classroom demo; its usage policy asks for light use only.
* TomTom Routing API - live and historic traffic. Needs a free developer key in the TOMTOM_API_KEY
  environment variable (free tier: 2,500 requests a day).

If a service is unreachable the app simply shows that the comparison is unavailable.
"""

from __future__ import annotations

import json
import os
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

OSRM_URL = os.environ.get("OSRM_URL", "https://router.project-osrm.org")
TOMTOM_URL = "https://api.tomtom.com"
TIMEOUT = 6.0
_CACHE: dict = {}
TTL_SECONDS = 300

PROVIDERS = {
    "osrm": {"label": "OSRM (OpenStreetMap)", "traffic": False,
             "about": "Open-source router on the same OpenStreetMap roads, without traffic."},
    "tomtom": {"label": "TomTom", "traffic": True,
               "about": "Commercial router with live and historic traffic."},
}

TOMTOM_MODE = {"Car": "car", "Two-wheeler": "motorcycle", "Bus": "bus"}


def tomtom_key() -> str:
    return os.environ.get("TOMTOM_API_KEY", "").strip()


def available() -> dict:
    return {
        "osrm": {**PROVIDERS["osrm"], "ready": True},
        "tomtom": {**PROVIDERS["tomtom"], "ready": bool(tomtom_key()),
                   "setup": None if tomtom_key() else "Set TOMTOM_API_KEY to a free TomTom developer key"},
        "default": "tomtom" if tomtom_key() else "osrm",
    }


def _get_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "ReRouter-student-project/1.0"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        return json.loads(resp.read().decode())


def _cached(key, fn):
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < TTL_SECONDS:
        return hit[1]
    out = fn()
    _CACHE[key] = (time.time(), out)
    return out


def parse_osrm(data: dict) -> dict:
    if data.get("code") != "Ok" or not data.get("routes"):
        raise ValueError(data.get("message") or data.get("code") or "no route")
    r = data["routes"][0]
    coords = [[lat, lon] for lon, lat in r["geometry"]["coordinates"]]
    return {"minutes": r["duration"] / 60, "km": r["distance"] / 1000, "coords": coords,
            "traffic_aware": False, "free_flow_minutes": r["duration"] / 60}


def parse_tomtom(data: dict) -> dict:
    routes = data.get("routes") or []
    if not routes:
        raise ValueError((data.get("error") or {}).get("description") or "no route")
    r = routes[0]
    s = r["summary"]
    coords = [[p["latitude"], p["longitude"]] for leg in r.get("legs", []) for p in leg.get("points", [])]
    free = s.get("noTrafficTravelTimeInSeconds")
    return {"minutes": s["travelTimeInSeconds"] / 60, "km": s["lengthInMeters"] / 1000, "coords": coords,
            "traffic_aware": True, "traffic_delay_minutes": s.get("trafficDelayInSeconds", 0) / 60,
            "free_flow_minutes": free / 60 if free is not None else None}


def next_departure(day: int, hour: int, minute: int, tz_name: str = "Asia/Kolkata",
                   now: datetime | None = None) -> str:
    """The next time it is weekday `day` (Mon=0) at hour:minute in the region, as ISO 8601 with offset."""
    try:
        from zoneinfo import ZoneInfo
        tz = ZoneInfo(tz_name)
    except Exception:  # no tz database (some Windows installs): India has no daylight saving
        tz = timezone(timedelta(hours=5, minutes=30))
    now = (now or datetime.now(timezone.utc)).astimezone(tz)
    t = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    t += timedelta(days=(day - t.weekday()) % 7)
    if t <= now:
        t += timedelta(days=7)
    return t.isoformat(timespec="seconds")


def route(provider: str, o: dict, d: dict, *, vehicle: str = "Car", depart: str | None = None) -> dict:
    """o, d: {lat, lon}. depart: ISO time with offset for a planned trip, None for now."""
    if provider == "osrm":
        path = f"{o['lon']:.6f},{o['lat']:.6f};{d['lon']:.6f},{d['lat']:.6f}"
        url = f"{OSRM_URL}/route/v1/driving/{path}?overview=full&geometries=geojson&alternatives=false&steps=false"
        key = ("osrm", path)
        return _cached(key, lambda: parse_osrm(_get_json(url)))
    if provider == "tomtom":
        k = tomtom_key()
        if not k:
            raise PermissionError("TomTom needs a free API key in TOMTOM_API_KEY")
        locs = f"{o['lat']:.6f},{o['lon']:.6f}:{d['lat']:.6f},{d['lon']:.6f}"
        q = {"key": k, "traffic": "true", "routeType": "fastest", "travelMode": TOMTOM_MODE.get(vehicle, "car"),
             "computeTravelTimeFor": "all", "departAt": depart or "now"}
        url = f"{TOMTOM_URL}/routing/1/calculateRoute/{locs}/json?{urllib.parse.urlencode(q)}"
        key = ("tomtom", locs, q["travelMode"], depart or "now")
        if depart is None:  # live traffic changes: cache "now" briefly only
            key = key + (int(time.time() // 120),)
        return _cached(key, lambda: parse_tomtom(_get_json(url)))
    raise ValueError(f"unknown provider {provider}")
