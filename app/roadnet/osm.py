"""Download a real road network from OpenStreetMap and turn it into a routable graph file.

Pipeline (run once per region, then the app works offline):
    1. Overpass API -> every drivable road way in the bounding box, with its geometry and tags
    2. Split ways at junctions -> road segments (a segment runs from one junction to the next)
    3. One-way rules (oneway=yes/-1, roundabouts, motorways) -> directed edges
    4. Keep the largest strongly connected component, so every junction can reach every other
    5. Places (universities, hospitals, bus stands, malls, sectors...) for the offline search
    6. Save as data/network/<region>.json.gz (compact, delta-encoded geometry)

Road data (c) OpenStreetMap contributors, available under the Open Database Licence (ODbL).
"""

from __future__ import annotations

import gzip
import json
import math
import re
import time
import urllib.parse
import urllib.request
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import connected_components

OVERPASS_URLS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]
USER_AGENT = "ReRouter-student-project/1.0 (route planner, one-off download)"

ROAD_CLASSES = [
    "motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link",
    "secondary", "secondary_link", "tertiary", "tertiary_link", "unclassified",
    "residential", "living_street",
]
MAIN_ROADS = {"motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link",
              "secondary", "secondary_link", "tertiary", "tertiary_link"}
ONEWAY_BY_DEFAULT = {"motorway", "motorway_link"}

POI_FILTERS = [
    'nwr["name"]["amenity"~"^(university|college|school|hospital|clinic|bus_station|police|townhall|'
    'cinema|marketplace|library|courthouse|fuel)$"]',
    'nwr["name"]["shop"~"^(mall|department_store|supermarket)$"]',
    'nwr["name"]["railway"~"^(station|halt)$"]',
    'nwr["name"]["aeroway"="aerodrome"]',
    'nwr["name"]["tourism"~"^(attraction|museum|zoo|theme_park|hotel)$"]',
    'nwr["name"]["leisure"~"^(park|stadium|sports_centre|water_park)$"]',
    'nwr["name"]["office"~"^(it|government)$"]',
    'node["name"]["place"~"^(city|town|suburb|neighbourhood|quarter|village)$"]',
]


# ---------------------------------------------------------------------------- download
def overpass_query(query: str, timeout: int = 300) -> dict:
    """POST a query to Overpass, trying each mirror in turn."""
    data = urllib.parse.urlencode({"data": query}).encode()
    last_err = None
    for url in OVERPASS_URLS:
        for attempt in range(2):
            try:
                req = urllib.request.Request(url, data=data, headers={"User-Agent": USER_AGENT})
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except Exception as err:  # network error, 429 or 504 from a busy server
                last_err = err
                time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"Overpass download failed on every mirror: {last_err}")


def roads_query(bbox) -> str:
    s, w, n, e = bbox
    classes = "|".join(ROAD_CLASSES)
    return (f'[out:json][timeout:300][maxsize:1073741824];'
            f'way["highway"~"^({classes})$"]["area"!="yes"]'
            f'["access"!~"^(private|no)$"]["motor_vehicle"!~"^(private|no)$"]({s},{w},{n},{e});'
            f'out body geom qt;')


def pois_query(bbox) -> str:
    s, w, n, e = bbox
    parts = "".join(f"{f}({s},{w},{n},{e});" for f in POI_FILTERS)
    return f"[out:json][timeout:180];({parts});out center tags qt;"


# ---------------------------------------------------------------------------- parsing
def parse_maxspeed(value) -> float:
    """'50', '50 km/h', '30 mph', 'IN:urban' -> km/h (0 when unknown)."""
    if not value:
        return 0.0
    m = re.search(r"(\d+(?:\.\d+)?)", str(value))
    if not m:
        return 0.0
    v = float(m.group(1))
    if "mph" in str(value):
        v *= 1.609
    return v if 5 <= v <= 150 else 0.0


def oneway_flag(tags: dict) -> int:
    """+1 = only forward, -1 = only backward, 0 = both directions."""
    ow = str(tags.get("oneway", "")).lower()
    if ow in ("yes", "true", "1"):
        return 1
    if ow in ("-1", "reverse"):
        return -1
    if ow in ("no", "false", "0"):
        return 0
    if tags.get("junction") in ("roundabout", "circular"):
        return 1
    if tags.get("highway") in ONEWAY_BY_DEFAULT:
        return 1
    return 0


def haversine_m(lat1, lon1, lat2, lon2):
    lat1, lon1, lat2, lon2 = map(np.radians, (lat1, lon1, lat2, lon2))
    a = np.sin((lat2 - lat1) / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    return 6371000.0 * 2 * np.arctan2(np.sqrt(a), np.sqrt(1 - a))


def polyline_length_m(coords) -> float:
    c = np.asarray(coords, dtype=float)
    if len(c) < 2:
        return 0.0
    return float(haversine_m(c[:-1, 0], c[:-1, 1], c[1:, 0], c[1:, 1]).sum())


def _road_name(tags: dict) -> str:
    name = tags.get("name:en") or tags.get("name") or ""
    ref = tags.get("ref") or ""
    if name and ref and ref not in name:
        return f"{name} ({ref})"
    return name or ref


def build_network(roads_json: dict, pois_json: dict | None, region: dict) -> dict:
    """Turn Overpass output into the compact network dict saved on disk."""
    ways = [el for el in roads_json.get("elements", [])
            if el.get("type") == "way" and len(el.get("nodes", [])) >= 2 and el.get("geometry")]

    # 1. Junctions: a node used by 2+ ways, used twice in one way, or a way end
    use = Counter()
    for w in ways:
        use.update(w["nodes"])
    junction = set()
    for w in ways:
        junction.add(w["nodes"][0])
        junction.add(w["nodes"][-1])
    junction.update(nid for nid, c in use.items() if c >= 2)

    # 2. Split ways into segments junction -> junction
    raw = []  # (node_ids, coords, tags)
    coord_of = {}
    for w in ways:
        ids, geom = w["nodes"], w["geometry"]
        if len(ids) != len(geom):
            continue
        pts = [(g["lat"], g["lon"]) for g in geom]
        for nid, p in zip(ids, pts):
            coord_of[nid] = p
        start = 0
        for i in range(1, len(ids)):
            if ids[i] in junction:
                raw.append((ids[start:i + 1], pts[start:i + 1], w.get("tags", {})))
                start = i

    # 3. Remove self-loops and parallel segments (split them at a middle vertex instead), so every
    #    (u, v) pair has at most one segment. Keeps path reconstruction unambiguous.
    segments, seen_pairs = [], set()
    stack = list(raw)
    while stack:
        ids, pts, tags = stack.pop()
        u, v = ids[0], ids[-1]
        pair = (min(u, v), max(u, v))
        if u == v or pair in seen_pairs:
            if len(ids) >= 3:
                mid = len(ids) // 2
                junction.add(ids[mid])
                stack.append((ids[:mid + 1], pts[:mid + 1], tags))
                stack.append((ids[mid:], pts[mid:], tags))
            continue
        seen_pairs.add(pair)
        segments.append((ids, pts, tags))

    # 4. Directed edges and the largest strongly connected component
    node_ids = sorted({s[0][0] for s in segments} | {s[0][-1] for s in segments})
    index = {nid: i for i, nid in enumerate(node_ids)}
    rows, cols = [], []
    for ids, _, tags in segments:
        a, b = index[ids[0]], index[ids[-1]]
        ow = oneway_flag(tags)
        if ow >= 0:
            rows.append(a); cols.append(b)
        if ow <= 0:
            rows.append(b); cols.append(a)
    n = len(node_ids)
    adj = csr_matrix((np.ones(len(rows)), (rows, cols)), shape=(n, n))
    _, labels = connected_components(adj, directed=True, connection="strong")
    biggest = np.bincount(labels).argmax()
    keep_node = labels == biggest

    kept_ids = [nid for i, nid in enumerate(node_ids) if keep_node[i]]
    new_index = {nid: i for i, nid in enumerate(kept_ids)}

    names, name_idx = [], {}
    seg_out = {k: [] for k in ("u", "v", "oneway", "hw", "name", "maxspeed", "lanes", "len", "geom")}
    for ids, pts, tags in segments:
        if ids[0] not in new_index or ids[-1] not in new_index:
            continue
        nm = _road_name(tags)
        if nm and nm not in name_idx:
            name_idx[nm] = len(names)
            names.append(nm)
        hw = tags.get("highway")
        seg_out["u"].append(new_index[ids[0]])
        seg_out["v"].append(new_index[ids[-1]])
        seg_out["oneway"].append(oneway_flag(tags))
        seg_out["hw"].append(ROAD_CLASSES.index(hw) if hw in ROAD_CLASSES else ROAD_CLASSES.index("unclassified"))
        seg_out["name"].append(name_idx.get(nm, -1))
        seg_out["maxspeed"].append(round(parse_maxspeed(tags.get("maxspeed"))))
        try:
            seg_out["lanes"].append(int(str(tags.get("lanes", "0")).split(";")[0]))
        except ValueError:
            seg_out["lanes"].append(0)
        seg_out["len"].append(round(max(polyline_length_m(pts), 0.5), 1))
        seg_out["geom"].append(encode_coords(pts))

    lat = [round(coord_of[nid][0] * 1e6) for nid in kept_ids]
    lon = [round(coord_of[nid][1] * 1e6) for nid in kept_ids]

    pois = parse_pois(pois_json) if pois_json else []
    return {
        "version": 1,
        "region": region,
        "attribution": "Road data © OpenStreetMap contributors (ODbL)",
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "road_classes": ROAD_CLASSES,
        "names": names,
        "nodes": {"lat": lat, "lon": lon, "osm_id": kept_ids},
        "segments": seg_out,
        "pois": pois,
    }


def poi_category(tags: dict) -> str:
    for key in ("amenity", "shop", "railway", "aeroway", "tourism", "leisure", "office", "place"):
        if key in tags:
            return f"{key}:{tags[key]}"
    return "other"


def parse_pois(pois_json: dict) -> list:
    out, seen = [], set()
    for el in pois_json.get("elements", []):
        tags = el.get("tags", {})
        name = tags.get("name:en") or tags.get("name")
        if not name:
            continue
        if el["type"] == "node":
            la, lo = el.get("lat"), el.get("lon")
        else:
            c = el.get("center") or {}
            la, lo = c.get("lat"), c.get("lon")
        if la is None or lo is None:
            continue
        key = (name.lower(), round(la, 3), round(lo, 3))
        if key in seen:
            continue
        seen.add(key)
        out.append([name, poi_category(tags), round(la, 6), round(lo, 6)])
    return out


# --------------------------------------------------------------------- geometry codec
def encode_coords(pts) -> list:
    """[(lat, lon), ...] -> flat list of integer deltas at 1e-5 degree (about 1 m)."""
    flat, plat, plon = [], 0, 0
    for la, lo in pts:
        ila, ilo = round(la * 1e5), round(lo * 1e5)
        flat.extend((ila - plat, ilo - plon))
        plat, plon = ila, ilo
    return flat


def decode_coords(flat) -> list:
    out, la, lo = [], 0, 0
    for i in range(0, len(flat), 2):
        la += flat[i]
        lo += flat[i + 1]
        out.append((la / 1e5, lo / 1e5))
    return out


# ------------------------------------------------------------------------------- disk
def save_network(net: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8") as f:
        json.dump(net, f, separators=(",", ":"))


def load_network_file(path: Path) -> dict:
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return json.load(f)


def bearing_deg(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    x = math.sin(dl) * math.cos(p2)
    y = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(x, y)) + 360) % 360
