"""Shortest-path algorithms on the real road graph, plus everything a trip needs.

Three implementations of the same search, so each can check the others:
  * dijkstra()      hand-written Dijkstra with a binary heap (what we explain in the viva)
  * astar()         same, guided by straight-line distance / top speed (admissible heuristic)
  * scipy_path()    SciPy's C implementation of Dijkstra, used for speed in the app
"""

from __future__ import annotations

import heapq
import math

import numpy as np
from scipy.sparse.csgraph import dijkstra as sp_dijkstra

INF = float("inf")


# ------------------------------------------------------------------ algorithms
def dijkstra(graph, weights, source, target, open_edge=None):
    """Returns (path_nodes, cost, settled_nodes_in_order)."""
    dist = {source: 0.0}
    prev = {}
    settled, done = [], set()
    pq = [(0.0, source)]
    while pq:
        d, u = heapq.heappop(pq)
        if u in done:
            continue
        done.add(u)
        settled.append(u)
        if u == target:
            break
        for e in graph.out_edges(u):
            if open_edge is not None and not open_edge[e]:
                continue
            v = int(graph.e_to[e])
            nd = d + weights[e]
            if nd < dist.get(v, INF):
                dist[v] = nd
                prev[v] = u
                heapq.heappush(pq, (nd, v))
    if target not in done:
        return None, INF, settled
    return _unwind(prev, source, target), dist[target], settled


def astar(graph, weights, source, target, heuristic, open_edge=None):
    """A*: priority = cost so far + heuristic[node]. Same answer as Dijkstra, fewer nodes settled."""
    g = {source: 0.0}
    prev = {}
    settled, done = [], set()
    pq = [(heuristic[source], 0.0, source)]
    while pq:
        _, d, u = heapq.heappop(pq)
        if u in done:
            continue
        done.add(u)
        settled.append(u)
        if u == target:
            break
        for e in graph.out_edges(u):
            if open_edge is not None and not open_edge[e]:
                continue
            v = int(graph.e_to[e])
            nd = d + weights[e]
            if nd < g.get(v, INF):
                g[v] = nd
                prev[v] = u
                heapq.heappush(pq, (nd + heuristic[v], nd, v))
    if target not in done:
        return None, INF, settled
    return _unwind(prev, source, target), g[target], settled


def _unwind(prev, source, target):
    path = [target]
    while path[-1] != source:
        path.append(prev[path[-1]])
    return path[::-1]


def scipy_path(graph, weights, source, target, open_edge=None):
    """Fast path: SciPy Dijkstra from the source. Returns (path_nodes, cost)."""
    m = graph.csr(weights, open_edge)
    dist, pred = sp_dijkstra(m, directed=True, indices=source, return_predecessors=True)
    if not np.isfinite(dist[target]):
        return None, INF
    path = [target]
    while path[-1] != source:
        path.append(int(pred[path[-1]]))
    return path[::-1], float(dist[target])


def path_edges(graph, path):
    return [graph.edge_of[(a, b)] for a, b in zip(path, path[1:])]


# ------------------------------------------------------------------ directions
def _turn(delta: float) -> tuple[str, str]:
    a = abs(delta)
    side = "right" if delta > 0 else "left"
    if a < 25:
        return "straight", "Continue"
    if a < 60:
        return f"slight-{side}", f"Keep {side}"
    if a < 140:
        return side, f"Turn {side}"
    return "uturn", "Make a U-turn"


def build_steps(graph, edges, seconds):
    """Turn-by-turn: merge consecutive edges on the same road, then name the turn between roads."""
    groups = []
    for e in edges:
        seg = int(graph.e_seg[e])
        name = graph.seg_name_str(seg)
        if groups and groups[-1]["name"] == name:
            groups[-1]["edges"].append(e)
            groups[-1]["m"] += float(graph.e_len[e])
            groups[-1]["s"] += float(seconds[e])
        else:
            groups.append({"name": name, "edges": [e], "m": float(graph.e_len[e]), "s": float(seconds[e])})

    # fold very short unnamed pieces into the previous road
    merged = []
    for grp in groups:
        if merged and not grp["name"] and grp["m"] < 120:
            merged[-1]["edges"] += grp["edges"]
            merged[-1]["m"] += grp["m"]
            merged[-1]["s"] += grp["s"]
        else:
            merged.append(grp)

    steps = []
    for i, grp in enumerate(merged):
        first = grp["edges"][0]
        start = graph.edge_coords(first)[0]
        road = grp["name"] or graph.road_class(int(graph.e_seg[first])).replace("_", " ") + " road"
        if i == 0:
            kind, text = "depart", f"Head out on {road}"
        else:
            prev_last = merged[i - 1]["edges"][-1]
            _, out_b = graph.edge_bearings(prev_last)
            in_b, _ = graph.edge_bearings(first)
            delta = (in_b - out_b + 540) % 360 - 180
            kind, verb = _turn(delta)
            text = f"{verb} {'on' if kind == 'straight' else 'onto'} {road}"
        steps.append({"kind": kind, "text": text, "road": road, "m": round(grp["m"]),
                      "s": round(grp["s"]), "lat": start[0], "lon": start[1]})
    if edges:
        end = graph.edge_coords(edges[-1])[-1]
        steps.append({"kind": "arrive", "text": "Arrive at your destination", "road": "", "m": 0, "s": 0,
                      "lat": end[0], "lon": end[1]})
    return steps


def describe_path(graph, edges, seconds, levels, speeds):
    """Geometry, totals and per-road detail for one route."""
    segs, total_m, total_s = [], 0.0, 0.0
    share = {"Low": 0.0, "Medium": 0.0, "High": 0.0}
    names = ["Low", "Medium", "High"]
    for e in edges:
        seg = int(graph.e_seg[e])
        lvl = names[int(levels[seg])]
        m = float(graph.e_len[e])
        total_m += m
        total_s += float(seconds[e])
        share[lvl] += m
        segs.append({"seg": seg, "level": lvl, "kmh": round(float(speeds[seg]), 1), "m": round(m),
                     "name": graph.seg_name_str(seg), "cls": graph.road_class(seg),
                     "coords": [[round(a, 5), round(b, 5)] for a, b in graph.edge_coords(e)]})
    return {"m": total_m, "s": total_s, "segments": segs,
            "traffic_share": {k: (v / total_m if total_m else 0) for k, v in share.items()}}


def overlap_ratio(graph, edges_a, edges_b) -> float:
    a = {int(graph.e_seg[e]) for e in edges_a}
    b = {int(graph.e_seg[e]) for e in edges_b}
    shared = sum(graph.seg_len[s] for s in a & b)
    return float(shared / max(min(graph.seg_len[list(a)].sum(), graph.seg_len[list(b)].sum()), 1))


def alternatives(graph, weights, source, target, best_edges, open_edge, k=1, penalty=1.6,
                 max_overlap=0.7, max_stretch=1.45):
    """Penalty method: make the best route's roads more expensive, search again, keep a route that is
    different enough and not much slower."""
    found, w = [], weights.copy()
    best_cost = float(weights[best_edges].sum())
    used = [best_edges]
    for _ in range(k * 3):
        for es in used:
            w[es] *= penalty
        path, _ = scipy_path(graph, w, source, target, open_edge)
        if not path:
            break
        edges = path_edges(graph, path)
        real = float(weights[edges].sum())
        if real <= best_cost * max_stretch and all(overlap_ratio(graph, edges, u) <= max_overlap for u in used):
            found.append(edges)
            if len(found) >= k:
                break
        used.append(edges)
    return found


def haversine_m(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
    return 6371000.0 * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
