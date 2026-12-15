"""Planner: ties the road graph, the CE-2 models, live weather and the routing algorithms together.

The Flask API (app/api_v2.py) is a thin layer over this class, and the tests use it directly.
"""

from __future__ import annotations

import os
import time
from functools import lru_cache
from pathlib import Path

import numpy as np

from . import external as X
from .calibration import Calibration
from . import router as R
from .graph import RoadGraph
from .osm import load_network_file
from .regions import DEFAULT_REGION, REGIONS
from .traffic import TRAFFIC, VEHICLES, WEATHERS, TrafficModel
from .weather import current_weather

ROOT = Path(__file__).resolve().parents[2]
NETWORK_DIR = ROOT / "data" / "network"

CATEGORY_LABELS = {
    "amenity:university": "University", "amenity:college": "College", "amenity:school": "School",
    "amenity:hospital": "Hospital", "amenity:clinic": "Clinic", "amenity:bus_station": "Bus stand",
    "amenity:police": "Police", "amenity:townhall": "Town hall", "amenity:cinema": "Cinema",
    "amenity:marketplace": "Market", "amenity:library": "Library", "amenity:courthouse": "Court",
    "amenity:fuel": "Fuel station", "shop:mall": "Mall", "shop:department_store": "Store",
    "shop:supermarket": "Supermarket", "railway:station": "Railway station", "railway:halt": "Railway halt",
    "aeroway:aerodrome": "Airport", "tourism:attraction": "Attraction", "tourism:museum": "Museum",
    "tourism:zoo": "Zoo", "tourism:theme_park": "Theme park", "tourism:hotel": "Hotel",
    "leisure:park": "Park", "leisure:stadium": "Stadium", "leisure:sports_centre": "Sports centre",
    "leisure:water_park": "Water park", "office:it": "IT office", "office:government": "Government office",
    "place:city": "City", "place:town": "Town", "place:suburb": "Area", "place:neighbourhood": "Neighbourhood",
    "place:quarter": "Area", "place:village": "Village", "road": "Road",
}
# Higher = shown first when names match equally well
CATEGORY_RANK = {"aeroway:aerodrome": 9, "railway:station": 8, "amenity:bus_station": 8, "amenity:university": 8,
                 "amenity:hospital": 7, "shop:mall": 7, "place:city": 7, "place:town": 7, "amenity:college": 6,
                 "tourism:attraction": 6, "place:suburb": 6, "leisure:park": 5, "place:village": 5,
                 "place:neighbourhood": 5, "road": 3, "amenity:fuel": 1}


def network_path(region: str | None = None) -> Path:
    env = os.environ.get("RER_NETWORK")
    if env:
        return Path(env)
    return NETWORK_DIR / f"{region or os.environ.get('RER_REGION', DEFAULT_REGION)}.json.gz"


class NetworkMissing(RuntimeError):
    pass


class Planner:
    def __init__(self, net: dict, engine):
        self.engine = engine
        self.g = RoadGraph(net)
        self.traffic = TrafficModel(self.g, engine)
        self._build_search()
        self._dep_cache: dict = {}
        self._len_csr = None
        self.calibration = Calibration()
        cfg = REGIONS.get(net["region"].get("key", ""), {})
        self.region = {**cfg, **net["region"]}
        self.landmarks = self._resolve_landmarks(self.region.get("landmarks", []))

    @classmethod
    def from_file(cls, path: Path, engine):
        if not path.exists():
            raise NetworkMissing(
                f"No road network at {path}. Run: python scripts/fetch_network.py (needs internet once).")
        return cls(load_network_file(path), engine)

    # ---------------------------------------------------------------- places
    def _build_search(self):
        g = self.g
        entries = []
        places = []
        for name, cat, la, lo in g.net.get("pois", []):
            entries.append({"name": name, "cat": cat, "lat": la, "lon": lo})
            if cat.startswith("place:") and cat not in ("place:city",):
                places.append((la, lo, name))
        # one entry per named road, at the middle of its longest piece
        best = {}
        for s in range(g.n_seg):
            ni = int(g.seg_name[s])
            if ni >= 0 and (ni not in best or g.seg_len[s] > g.seg_len[best[ni]]):
                best[ni] = s
        for ni, s in best.items():
            pts = g.seg_coords(s)
            la, lo = pts[len(pts) // 2]
            entries.append({"name": g.names[ni], "cat": "road", "lat": la, "lon": lo})
        self._places = np.array([[p[0], p[1]] for p in places]) if places else np.zeros((0, 2))
        self._place_names = [p[2] for p in places]
        for e in entries:
            e["label"] = CATEGORY_LABELS.get(e["cat"], e["cat"].split(":")[-1].replace("_", " ").title())
            e["area"] = "" if e["cat"].startswith("place:") else self._area_of(e["lat"], e["lon"], e["name"])
            e["_key"] = e["name"].lower()
        self._entries = entries

    def _area_of(self, lat, lon, own_name=""):
        if not len(self._places):
            return ""
        d = (self._places[:, 0] - lat) ** 2 + ((self._places[:, 1] - lon) * 0.86) ** 2
        for i in np.argsort(d)[:2]:
            if self._place_names[i] != own_name and d[i] < 0.03 ** 2:
                return self._place_names[i]
        return ""

    def search(self, q: str, limit: int = 8):
        q = " ".join(q.lower().split())
        if len(q) < 2:
            return []
        words = q.split()
        scored = []
        for e in self._entries:
            k = e["_key"]
            if k == q:
                s = 100
            elif k.startswith(q):
                s = 80
            elif any(w.startswith(q) for w in k.split()):
                s = 60
            elif all(w in k for w in words):
                s = 40
            else:
                continue
            scored.append((s + CATEGORY_RANK.get(e["cat"], 2) - len(k) / 100, e))
        scored.sort(key=lambda x: -x[0])
        out, seen = [], set()
        for _, e in scored:
            key = (e["_key"], e["label"])
            if key in seen:
                continue
            seen.add(key)
            out.append({k: v for k, v in e.items() if not k.startswith("_")})
            if len(out) >= limit:
                break
        return out

    def _resolve_landmarks(self, groups):
        out = []
        for names in groups:
            for name in names:
                hits = [h for h in self.search(name, 3) if h["cat"] != "road"]
                if hits:
                    h = hits[0]
                    out.append({"short": names[0], **h})
                    break
        return out

    # ------------------------------------------------------------ info
    def info(self):
        g = self.g
        r = self.engine.results
        return {
            "region": {k: self.region.get(k) for k in ("key", "name", "bbox", "center", "zoom", "timezone")},
            "bbox": g.bbox,
            "attribution": g.attribution,
            "fetched_at": g.fetched_at,
            "network": g.summary(),
            "landmarks": self.landmarks,
            "levels": {"traffic": TRAFFIC, "weather": WEATHERS, "vehicle": ["Car", "Two-wheeler", "Bus"]},
            "peak_hours": [8, 9, 10, 17, 18, 19],
            "model": {"r2": r["final_reg"]["R2"], "mae": r["final_reg"]["MAE"],
                      "recall": r["final_clf"]["recall"], "f1": r["final_clf"]["f1"],
                      "base_speed": self.traffic.base_speed,
                      "factors": {w: self.traffic.factor_table(w) for w in WEATHERS}},
            "calibration": self.calibration.summary(),
        }

    def weather(self):
        c = self.region.get("center") or [float(self.g.lat.mean()), float(self.g.lon.mean())]
        return current_weather(c[0], c[1])

    # ------------------------------------------------------------ routing
    def snap(self, lat, lon):
        node = self.g.nearest_node(lat, lon)
        return {"node": node, "lat": float(self.g.lat[node]), "lon": float(self.g.lon[node]),
                "offset_m": round(self.g.distance_to_node_m(node, lat, lon))}

    def _conditions(self, p):
        vehicle = VEHICLES.get(p.get("vehicle", "Car"), "Car")
        snap = self.traffic.snapshot(p["hour"], p["weather"], vehicle, p["seed"], p.get("incidents"))
        secs = self.traffic.edge_seconds(snap["speed"])
        k = self.calibration.factor(p["hour"])  # learned from finished trips (1.0 until retrained)
        if k != 1.0:
            secs = secs * k
        open_edge = snap["open"][self.g.e_seg]
        return vehicle, snap, secs, open_edge

    def plan(self, p: dict):
        """p: origin{lat,lon}, destination{lat,lon}, hour, minute, day, weather, vehicle, seed, incidents."""
        t0 = time.perf_counter()
        g = self.g
        o, d = self.snap(**p["origin"]), self.snap(**p["destination"])
        vehicle, snap, secs, open_edge = self._conditions(p)
        out = {"origin": o, "destination": d, "routes": []}
        if o["node"] == d["node"]:
            out["error"] = "Start and destination are at the same junction. Pick points further apart."
            return out

        fast_path, _ = R.scipy_path(g, secs, o["node"], d["node"], open_edge)
        if not fast_path:
            out["error"] = "No route: closed roads cut the destination off. Reopen a road and try again."
            return out
        short_path, _ = R.scipy_path(g, g.e_len, o["node"], d["node"], open_edge)
        fast_e = R.path_edges(g, fast_path)
        short_e = R.path_edges(g, short_path)
        alt_e = R.alternatives(g, secs, o["node"], d["node"], fast_e, open_edge, k=1)

        def pack(kind, label, edges):
            info = R.describe_path(g, edges, secs, snap["levels"], snap["speed"])
            share_m = {k: v * info["m"] for k, v in info["traffic_share"].items()}
            return {"id": kind, "label": label, "km": info["m"] / 1000, "minutes": info["s"] / 60,
                    "traffic_share": info["traffic_share"], "segments": info["segments"],
                    "steps": R.build_steps(g, edges, secs),
                    "congestion_risk": self.traffic.congestion_risk(share_m, p["weather"], vehicle,
                                                                   p["hour"], p.get("day", 2)),
                    "_edges": edges}

        fastest = pack("fastest", "ReRouter pick", fast_e)
        routes = [fastest]
        same = fast_e == short_e
        if not same:
            routes.append(pack("shortest", "Shortest distance", short_e))
        for edges in alt_e:
            if edges != short_e:
                routes.append(pack("alternative", "Alternative", edges))
                break
        for r in routes:
            r["via"] = self._via(r["_edges"], [x["_edges"] for x in routes if x is not r])
        self._context_lines(routes, same)
        short_minutes = fastest["minutes"] if same else routes[1]["minutes"]
        short_km = fastest["km"] if same else routes[1]["km"]
        for r in routes:
            r.pop("_edges")
        out["routes"] = routes
        out["comparison"] = {"same_as_shortest": same, "saved_min": short_minutes - fastest["minutes"],
                             "saved_pct": (short_minutes - fastest["minutes"]) / short_minutes * 100 if short_minutes else 0,
                             "extra_km": fastest["km"] - short_km}
        out["conditions"] = {"hour": p["hour"], "minute": p.get("minute", 0), "day": p.get("day", 2),
                             "weather": p["weather"], "vehicle": p.get("vehicle", "Car"),
                             "seed": p["seed"], "factors": self.traffic.factor_table(p["weather"]),
                             "incidents": len(p.get("incidents") or {})}
        out["ms"] = round((time.perf_counter() - t0) * 1000)
        return out

    def _via(self, edges, others):
        g = self.g
        other = {int(g.e_seg[e]) for es in others for e in es}
        length = {}
        for e in edges:
            s = int(g.e_seg[e])
            nm = g.seg_name_str(s)
            if nm and s not in other:
                length[nm] = length.get(nm, 0) + g.seg_len[s]
        if not length:
            for e in edges:
                s = int(g.e_seg[e])
                nm = g.seg_name_str(s)
                if nm:
                    length[nm] = length.get(nm, 0) + g.seg_len[s]
        return max(length, key=length.get) if length else ""

    def _context_lines(self, routes, same):
        fastest = routes[0]
        if same:
            fastest["context"] = "Shortest route is also the fastest right now"
            fastest["badge"] = "Fastest · Shortest"
        else:
            short = routes[1]
            fast_roads = {s["seg"] for s in fastest["segments"]}
            jam = {}
            for s in short["segments"]:
                if s["level"] == "High" and s["seg"] not in fast_roads and s["name"]:
                    jam[s["name"]] = jam.get(s["name"], 0) + s["m"]
            saved = short["minutes"] - fastest["minutes"]
            if jam:
                fastest["context"] = f"Avoids heavy traffic on {max(jam, key=jam.get)}"
            else:
                fastest["context"] = f"Faster roads save {saved:.0f} min despite the extra distance"
            fastest["badge"] = "Fastest"
            dkm = fastest["km"] - short["km"]
            short["context"] = (f"{saved:.0f} min slower, {dkm:.1f} km shorter" if dkm >= 0.05
                                else f"{saved:.0f} min slower over the same distance")
        for r in routes[1:]:
            if r["id"] == "alternative":
                diff = r["minutes"] - fastest["minutes"]
                lead = f"{diff:.0f} min slower" if diff >= 0.5 else "About as fast"
                r["context"] = lead + (f" via {r['via']}" if r["via"] else ", on different roads")

    # ------------------------------------------------------------ departure planner
    def departure(self, p: dict):
        """Expected trip time (over P(traffic | hour)) for every departure hour of the day."""
        g = self.g
        o, d = self.snap(**p["origin"]), self.snap(**p["destination"])
        vehicle = VEHICLES.get(p.get("vehicle", "Car"), "Car")
        key = (o["node"], d["node"], p["weather"], vehicle)
        if key not in self._dep_cache:
            curve = []
            for h in range(24):
                speed = self.traffic.expected_speed(h, p["weather"], vehicle)
                secs = self.traffic.edge_seconds(speed)
                path, cost = R.scipy_path(g, secs, o["node"], d["node"])
                curve.append(cost / 60 if path else None)
            self._dep_cache[key] = curve
        curve = [c * self.calibration.factor(h) if c is not None else None
                 for h, c in enumerate(self._dep_cache[key])]
        h0 = p["hour"]
        window = [(h0 + dh) % 24 for dh in range(-p.get("before", 1), p.get("after", 3) + 1)]
        options = sorted(({"hour": h, "minutes": curve[h]} for h in window if curve[h] is not None),
                         key=lambda x: x["minutes"])
        return {"curve": curve, "desired": {"hour": h0, "minutes": curve[h0]}, "best": options[0] if options else None,
                "options": options, "window": window, "peak_hours": [8, 9, 10, 17, 18, 19]}

    # ------------------------------------------------------------ explain (viva)
    def explain(self, p: dict, max_points: int = 3500):
        g = self.g
        o, d = self.snap(**p["origin"]), self.snap(**p["destination"])
        vehicle, snap, secs, open_edge = self._conditions(p)
        t = time.perf_counter()
        dj_path, dj_cost, dj_settled = R.dijkstra(g, secs, o["node"], d["node"], open_edge)
        t_dj = (time.perf_counter() - t) * 1000
        vmax = float(np.max(g.e_len / secs)) if len(secs) else 30.0
        h = g.heuristic_seconds(d["node"], vmax)
        t = time.perf_counter()
        as_path, as_cost, as_settled = R.astar(g, secs, o["node"], d["node"], h, open_edge)
        t_as = (time.perf_counter() - t) * 1000
        t = time.perf_counter()
        sp_path, sp_cost = R.scipy_path(g, secs, o["node"], d["node"], open_edge)
        t_sp = (time.perf_counter() - t) * 1000

        def pts(nodes):
            step = max(1, len(nodes) // max_points)
            return [[round(float(g.lat[n]), 5), round(float(g.lon[n]), 5)] for n in nodes[::step]]

        roads = []
        if sp_path:
            seen = set()
            for e in R.path_edges(g, sp_path):
                s = int(g.e_seg[e])
                key = (g.seg_name_str(s), g.road_class(s))
                if key in seen:
                    continue
                seen.add(key)
                lvl = TRAFFIC[int(snap["levels"][s])]
                roads.append({"name": key[0] or "(unnamed)", "cls": key[1],
                              "free_flow": round(float(self.traffic.vehicle_cap(self.traffic.seg_freeflow[s:s + 1], vehicle)[0]), 1),
                              "level": lvl, "factor": round(self.traffic.factor[(lvl, p["weather"])], 3),
                              "kmh": round(float(snap["speed"][s]), 1)})
        return {
            "dijkstra": {"settled": len(dj_settled), "ms": round(t_dj), "minutes": dj_cost / 60, "points": pts(dj_settled)},
            "astar": {"settled": len(as_settled), "ms": round(t_as), "minutes": as_cost / 60, "points": pts(as_settled),
                      "vmax_kmh": round(vmax * 3.6, 1)},
            "scipy": {"ms": round(t_sp), "minutes": sp_cost / 60},
            "agree": bool(dj_path == as_path == sp_path) or abs(dj_cost - as_cost) < 1e-6,
            "model_terms": self.engine.speed_breakdown("High", p["weather"]),
            "factors": self.traffic.factor_table(p["weather"]),
            "base_speed": self.traffic.base_speed,
            "roads": roads[:12],
            "graph": g.summary(),
        }

    # ------------------------------------------------------------ outside routers
    def match_path(self, coords, step_m: float = 120.0, max_snap_m: float = 150.0):
        """Map-match a polyline [[lat, lon], ...] onto our graph: snap points to junctions every ~step_m,
        then join them with the shortest road path. Returns the list of directed edges."""
        from scipy.sparse.csgraph import dijkstra as sp_dijkstra
        g = self.g
        if len(coords) < 2:
            return []
        pts, acc = [coords[0]], 0.0
        for a, b in zip(coords, coords[1:]):
            acc += R.haversine_m(a[0], a[1], b[0], b[1])
            if acc >= step_m:
                pts.append(b)
                acc = 0.0
        pts.append(coords[-1])
        nodes = []
        for la, lo in pts:
            n = g.nearest_node(la, lo)
            if g.distance_to_node_m(n, la, lo) > max_snap_m:
                continue  # this stretch is off our map
            if not nodes or nodes[-1] != n:
                nodes.append(n)
        if self._len_csr is None:
            self._len_csr = g.csr(g.e_len)
        edges = []
        for a, b in zip(nodes, nodes[1:]):
            straight = R.haversine_m(g.lat[a], g.lon[a], g.lat[b], g.lon[b])
            dist, pred = sp_dijkstra(self._len_csr, directed=True, indices=a, return_predecessors=True,
                                     limit=max(600.0, 4 * straight))
            if not np.isfinite(dist[b]):
                continue
            path = [b]
            while path[-1] != a:
                path.append(int(pred[path[-1]]))
            for e in R.path_edges(g, path[::-1]):
                # drop there-and-back spurs that snapping can create
                if edges and g.e_from[edges[-1]] == g.e_to[e] and g.e_to[edges[-1]] == g.e_from[e]:
                    edges.pop()
                else:
                    edges.append(e)
        return edges

    def compare_external(self, p: dict, provider: str = "auto", now: bool = True):
        """Route from an outside service, priced on our model under the same conditions as ReRouter's."""
        prov = X.available()
        if provider == "auto":
            provider = prov["default"]
        if provider not in X.PROVIDERS:
            raise ValueError(f"provider must be one of {sorted(X.PROVIDERS)}")
        label = X.PROVIDERS[provider]["label"]
        out = {"provider": provider, "label": label, "about": X.PROVIDERS[provider]["about"],
               "traffic_aware": X.PROVIDERS[provider]["traffic"], "providers": prov}
        depart = None if now else X.next_departure(p.get("day", 2), p["hour"], p.get("minute", 0),
                                                    self.region.get("timezone", "Asia/Kolkata"))
        try:
            theirs = X.route(provider, p["origin"], p["destination"], vehicle=p.get("vehicle", "Car"), depart=depart)
        except PermissionError as err:
            return {**out, "available": False, "reason": str(err), "setup": True}
        except Exception as err:  # offline, timeout, service error
            return {**out, "available": False, "reason": f"{label} could not be reached ({type(err).__name__})"}

        g = self.g
        o, d = self.snap(**p["origin"]), self.snap(**p["destination"])
        vehicle, snap, secs, open_edge = self._conditions(p)
        ours_path, ours_cost = R.scipy_path(g, secs, o["node"], d["node"], open_edge)
        ours_edges = R.path_edges(g, ours_path) if ours_path else []
        matched = self.match_path(theirs["coords"])
        matched_km = float(g.e_len[matched].sum()) / 1000 if matched else 0.0
        ratio = matched_km / theirs["km"] if theirs["km"] else 0.0
        fair = 0.8 <= ratio <= 1.25
        their_on_ours = float(secs[matched].sum()) / 60 if matched else None
        uses_closed = bool(matched) and not bool(open_edge[matched].all())
        ours_min = ours_cost / 60 if ours_path else None
        ours_segs = {int(g.e_seg[e]) for e in ours_edges}
        their_segs = {int(g.e_seg[e]) for e in matched}
        shared = float(g.seg_len[list(ours_segs & their_segs)].sum()) if ours_segs else 0.0
        same_share = shared / max(float(g.seg_len[list(ours_segs)].sum()), 1.0) if ours_segs else 0.0

        step = max(1, len(theirs["coords"]) // 800)
        coords = theirs["coords"][::step]
        if coords[-1] != theirs["coords"][-1]:
            coords.append(theirs["coords"][-1])
        out.update({
            "available": True,
            "theirs": {"minutes": theirs["minutes"], "km": theirs["km"], "coords": coords,
                       "free_flow_minutes": theirs.get("free_flow_minutes"),
                       "traffic_delay_minutes": theirs.get("traffic_delay_minutes")},
            "on_our_model": {"minutes": their_on_ours if fair else None, "km": matched_km,
                             "match_ratio": round(ratio, 3), "fair": fair, "uses_closed": uses_closed},
            "rerouter": {"minutes": ours_min, "km": float(g.e_len[ours_edges].sum()) / 1000 if ours_edges else None},
            "same_roads_share": round(same_share, 3),
            "depart": depart or "now",
        })
        out["summary"] = self._external_summary(out)
        return out

    @staticmethod
    def _external_summary(c):
        label, t, m, r = c["label"], c["theirs"], c["on_our_model"], c["rerouter"]
        lines = []
        if c["traffic_aware"]:
            delay = t.get("traffic_delay_minutes") or 0
            lines.append(f"{label} expects {t['minutes']:.0f} min for {t['km']:.1f} km with its own traffic data"
                         + (f" ({delay:.0f} min of that is traffic delay)." if delay >= 1 else "."))
        else:
            lines.append(f"{label} says {t['minutes']:.0f} min for {t['km']:.1f} km, assuming empty roads.")
        if not m["fair"]:
            lines.append("Its route could not be matched closely enough to our map for a like-for-like time.")
        elif m["uses_closed"]:
            lines.append("Its route uses a road you closed, so ReRouter goes around it.")
        elif r["minutes"] is not None:
            theirs_min, ours_min = round(m["minutes"]), round(r["minutes"])
            diff = theirs_min - ours_min
            if diff >= 1:
                lines.append(f"Under the same simulated traffic, its route takes {theirs_min} min: "
                             f"{diff} min slower than ReRouter's pick.")
            elif diff <= -1:
                lines.append(f"Under the same simulated traffic, its route takes {theirs_min} min: "
                             f"{-diff} min quicker than ReRouter's pick.")
            else:
                lines.append("Under the same simulated traffic, its route takes about as long as ReRouter's pick.")
        if m["fair"]:
            lines.append(f"Both use the same roads for {c['same_roads_share'] * 100:.0f}% of ReRouter's route.")
        return lines

    def segment_point(self, seg: int):
        """Midpoint and name of a road segment, for a report's pin."""
        g = self.g
        u, v = int(g.seg_u[seg]), int(g.seg_v[seg])
        return {"lat": round(float(g.lat[u] + g.lat[v]) / 2, 6), "lon": round(float(g.lon[u] + g.lon[v]) / 2, 6),
                "road": g.seg_name_str(seg) or ""}

    # ------------------------------------------------------------ map layers
    def main_geometry(self):
        idx = np.where(self.g.seg_is_main)[0]
        return {"ids": idx.tolist(), "cls": [self.g.road_class(int(s)) for s in idx],
                "geom": [self.g._geom_flat[int(s)] for s in idx]}

    def basemap(self):
        g = self.g
        return {"cls": [int(c) for c in g.seg_hw], "classes": g.road_classes, "geom": g._geom_flat}

    def main_traffic(self, p: dict):
        vehicle = VEHICLES.get(p.get("vehicle", "Car"), "Car")
        snap = self.traffic.snapshot(p["hour"], p["weather"], vehicle, p["seed"], p.get("incidents"))
        idx = np.where(self.g.seg_is_main)[0]
        levels = "".join(str(int(x)) for x in snap["levels"][idx])
        closed = [int(s) for s in np.where(~snap["open"])[0]]
        share = np.bincount(snap["levels"], weights=self.g.seg_len, minlength=3)
        return {"levels": levels, "closed": closed,
                "network_share": dict(zip(TRAFFIC, (share / share.sum()).round(3).tolist()))}

    def segment(self, seg: int, p: dict):
        g = self.g
        vehicle = VEHICLES.get(p.get("vehicle", "Car"), "Car")
        snap = self.traffic.snapshot(p["hour"], p["weather"], vehicle, p["seed"], p.get("incidents"))
        lvl = TRAFFIC[int(snap["levels"][seg])]
        ff = float(self.traffic.vehicle_cap(self.traffic.seg_freeflow[seg:seg + 1], vehicle)[0])
        return {"seg": seg, "name": g.seg_name_str(seg) or "Unnamed road", "cls": g.road_class(seg),
                "m": round(float(g.seg_len[seg])), "oneway": int(g.seg_oneway[seg]),
                "speed_limit": int(g.seg_maxspeed[seg]) or None, "free_flow": round(ff, 1),
                "level": lvl, "factor": round(self.traffic.factor[(lvl, p["weather"])], 3),
                "kmh": round(float(snap["speed"][seg]), 1), "open": bool(snap["open"][seg]),
                "incident": (p.get("incidents") or {}).get(str(seg)) or (p.get("incidents") or {}).get(seg),
                "coords": g.seg_coords(seg)}


@lru_cache(maxsize=1)
def get_planner():
    import sys
    sys.path.insert(0, str(ROOT / "app"))
    from engine import get_engine  # noqa: E402
    return Planner.from_file(network_path(), get_engine())
