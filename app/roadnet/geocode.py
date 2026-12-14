"""Online place search (any address or shop name) through OpenStreetMap's Nominatim service.

The offline search in service.py only knows the named places inside the downloaded road file.
This adds a fallback for everything else ("Sector 22 market", "Hotel Mountview", a street address),
limited to the region's box so results are always routable.

Nominatim is free and needs no key, but its usage policy asks for:
  * at most one request a second (enforced here, server-wide),
  * an identifying User-Agent (set here; add a contact email with NOMINATIM_EMAIL if you deploy),
  * no search-as-you-type, so the UIs only call this when the user asks ("Search online" / Enter).
Results are cached for a day. If the service can't be reached, the app keeps working with the
offline search, the landmark list and tapping the map.

Set RER_ONLINE_SEARCH=0 to switch it off, or NOMINATIM_URL to use your own Nominatim server.
"""

from __future__ import annotations

import json
import os
import threading
import time
import urllib.parse
import urllib.request

NOMINATIM_URL = os.environ.get("NOMINATIM_URL", "https://nominatim.openstreetmap.org").rstrip("/")
TIMEOUT = 5.0
CACHE_TTL = 24 * 3600
MIN_INTERVAL = 1.05          # seconds between calls, per the usage policy

_cache: dict = {}
_lock = threading.Lock()
_last_call = [0.0]


def enabled() -> bool:
    return os.environ.get("RER_ONLINE_SEARCH", "1").strip() not in ("0", "false", "no", "off")


def _user_agent() -> str:
    email = os.environ.get("NOMINATIM_EMAIL", "").strip()
    return "ReRouter-route-planner/1.0" + (f" ({email})" if email else "")


def _fetch(url: str) -> list:
    with _lock:                                   # one request at a time, at most one a second
        wait = MIN_INTERVAL - (time.time() - _last_call[0])
        if wait > 0:
            time.sleep(wait)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": _user_agent(), "Accept-Language": "en"})
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                return json.loads(resp.read().decode("utf-8"))
        finally:
            _last_call[0] = time.time()


def _label(item: dict) -> tuple[str, str]:
    """Short name + the area it is in, from a Nominatim jsonv2 result."""
    addr = item.get("address") or {}
    name = item.get("name") or ""
    if not name:
        road = addr.get("road", "")
        num = addr.get("house_number", "")
        name = f"{num} {road}".strip() or item.get("display_name", "").split(",")[0]
    area_parts = []
    for k in ("suburb", "neighbourhood", "quarter", "city", "town", "village", "county"):
        v = addr.get(k)
        if v and v != name and v not in area_parts:
            area_parts.append(v)
        if len(area_parts) == 2:
            break
    return name.strip(), ", ".join(area_parts)


def search(q: str, bbox, limit: int = 6, fetch=None) -> dict:
    """bbox = (south, west, north, east). Returns {available, results:[{name, area, label, lat, lon, cat}]}."""
    q = " ".join((q or "").split())[:100]
    if len(q) < 3:
        return {"available": True, "results": []}
    if not enabled():
        return {"available": False, "reason": "disabled", "results": []}
    s, w, n, e = bbox
    key = (q.lower(), tuple(round(v, 3) for v in bbox), limit)
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < CACHE_TTL:
        return hit[1]
    params = {"q": q, "format": "jsonv2", "addressdetails": 1, "limit": max(1, min(limit, 10)),
              "viewbox": f"{w},{n},{e},{s}", "bounded": 1}
    url = f"{NOMINATIM_URL}/search?{urllib.parse.urlencode(params)}"
    try:
        raw = (fetch or _fetch)(url)
    except Exception as err:                       # offline, blocked, timed out, rate-limited
        return {"available": False, "reason": type(err).__name__, "results": []}
    results, seen = [], set()
    for item in raw if isinstance(raw, list) else []:
        try:
            lat, lon = float(item["lat"]), float(item["lon"])
        except (KeyError, TypeError, ValueError):
            continue
        if not (s <= lat <= n and w <= lon <= e):
            continue
        name, area = _label(item)
        if not name or (name.lower(), round(lat, 3), round(lon, 3)) in seen:
            continue
        seen.add((name.lower(), round(lat, 3), round(lon, 3)))
        kind = (item.get("type") or item.get("category") or "place").replace("_", " ")
        results.append({"name": name, "area": area, "label": kind.capitalize(),
                        "lat": round(lat, 6), "lon": round(lon, 6), "cat": "online"})
    out = {"available": True, "source": "OpenStreetMap Nominatim", "results": results}
    _cache[key] = (time.time(), out)
    return out
