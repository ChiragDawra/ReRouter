"""RoadGraph: the real road network held in memory, ready for routing.

Nodes are junctions; each road segment gives one directed edge per allowed direction.
All per-edge data lives in NumPy arrays so travel times for the whole city can be
recomputed in a few milliseconds whenever hour, weather or traffic changes.
"""

from __future__ import annotations

import math
from functools import cached_property

import numpy as np
from scipy.sparse import csr_matrix

from .osm import MAIN_ROADS, bearing_deg, decode_coords


class RoadGraph:
    def __init__(self, net: dict):
        self.net = net
        self.region = net["region"]
        self.attribution = net.get("attribution", "© OpenStreetMap contributors")
        self.fetched_at = net.get("fetched_at")
        self.road_classes = net["road_classes"]
        self.names = net["names"]
        self.lat = np.asarray(net["nodes"]["lat"], dtype=float) / 1e6
        self.lon = np.asarray(net["nodes"]["lon"], dtype=float) / 1e6
        self.n = len(self.lat)

        s = net["segments"]
        self.seg_u = np.asarray(s["u"], dtype=np.int64)
        self.seg_v = np.asarray(s["v"], dtype=np.int64)
        self.seg_oneway = np.asarray(s["oneway"], dtype=np.int8)
        self.seg_hw = np.asarray(s["hw"], dtype=np.int16)
        self.seg_name = np.asarray(s["name"], dtype=np.int64)
        self.seg_maxspeed = np.asarray(s["maxspeed"], dtype=float)
        self.seg_len = np.asarray(s["len"], dtype=float)          # metres
        self._geom_flat = s["geom"]
        self.n_seg = len(self.seg_u)
        main_idx = [self.road_classes.index(c) for c in MAIN_ROADS if c in self.road_classes]
        self.seg_is_main = np.isin(self.seg_hw, main_idx)

        # Directed edges: (from, to, segment, +1 forward / -1 reversed geometry)
        fw = self.seg_oneway >= 0
        bw = self.seg_oneway <= 0
        seg_ids = np.arange(self.n_seg)
        self.e_from = np.concatenate([self.seg_u[fw], self.seg_v[bw]])
        self.e_to = np.concatenate([self.seg_v[fw], self.seg_u[bw]])
        self.e_seg = np.concatenate([seg_ids[fw], seg_ids[bw]])
        self.e_dir = np.concatenate([np.ones(fw.sum(), np.int8), -np.ones(bw.sum(), np.int8)])
        self.n_edge = len(self.e_from)
        self.e_len = self.seg_len[self.e_seg]

        # Adjacency lists for the hand-written Dijkstra / A*
        order = np.argsort(self.e_from, kind="stable")
        self._adj_start = np.searchsorted(self.e_from[order], np.arange(self.n + 1))
        self._adj_order = order
        self.edge_of = {(int(a), int(b)): i for i, (a, b) in enumerate(zip(self.e_from, self.e_to))}

        # For nearest-junction lookup (equirectangular projection is plenty at city scale)
        self._coslat = math.cos(math.radians(float(self.lat.mean())))

    # ------------------------------------------------------------------ helpers
    def out_edges(self, u: int):
        return self._adj_order[self._adj_start[u]:self._adj_start[u + 1]]

    def csr(self, weights: np.ndarray, mask: np.ndarray | None = None) -> csr_matrix:
        """Sparse matrix of edge weights for SciPy. Masked-out edges are dropped (road closed)."""
        w = np.maximum(weights, 1e-6)
        if mask is not None:
            return csr_matrix((w[mask], (self.e_from[mask], self.e_to[mask])), shape=(self.n, self.n))
        return csr_matrix((w, (self.e_from, self.e_to)), shape=(self.n, self.n))

    def nearest_node(self, lat: float, lon: float) -> int:
        dy = self.lat - lat
        dx = (self.lon - lon) * self._coslat
        return int(np.argmin(dx * dx + dy * dy))

    def distance_to_node_m(self, node: int, lat: float, lon: float) -> float:
        dy = (self.lat[node] - lat) * 111_195
        dx = (self.lon[node] - lon) * 111_195 * self._coslat
        return float(math.hypot(dx, dy))

    def seg_coords(self, seg: int):
        return decode_coords(self._geom_flat[seg])

    def edge_coords(self, edge: int):
        pts = self.seg_coords(int(self.e_seg[edge]))
        return pts if self.e_dir[edge] > 0 else pts[::-1]

    def seg_name_str(self, seg: int) -> str:
        i = int(self.seg_name[seg])
        return self.names[i] if i >= 0 else ""

    def road_class(self, seg: int) -> str:
        return self.road_classes[int(self.seg_hw[seg])]

    def edge_bearings(self, edge: int):
        """Bearing when entering and when leaving an edge (for turn instructions)."""
        pts = self.edge_coords(edge)
        a, b = pts[0], pts[1]
        c, d = pts[-2], pts[-1]
        return bearing_deg(*a, *b), bearing_deg(*c, *d)

    def heuristic_seconds(self, target: int, vmax_ms: float) -> np.ndarray:
        """Straight-line distance to target / top speed: never overestimates, so A* stays optimal."""
        lat1, lon1 = np.radians(self.lat), np.radians(self.lon)
        lat2, lon2 = math.radians(self.lat[target]), math.radians(self.lon[target])
        a = np.sin((lat2 - lat1) / 2) ** 2 + np.cos(lat1) * math.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
        return 6371000.0 * 2 * np.arctan2(np.sqrt(a), np.sqrt(1 - a)) / vmax_ms

    @cached_property
    def bbox(self):
        return [float(self.lat.min()), float(self.lon.min()), float(self.lat.max()), float(self.lon.max())]

    def summary(self) -> dict:
        km = float(self.seg_len.sum() / 1000)
        return {"junctions": self.n, "segments": self.n_seg, "directed_edges": self.n_edge,
                "road_km": round(km, 1), "one_way_segments": int((self.seg_oneway != 0).sum()),
                "named_roads": len(self.names), "places": len(self.net.get("pois", []))}
