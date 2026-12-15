"""The three shortest-path implementations must agree, and route choices must make sense."""
import random

import numpy as np
import pytest

from roadnet import router as R
from conftest import trip


def _weights(planner, hour=18, weather="Rain", seed=1):
    snap = planner.traffic.snapshot(hour, weather, "Car", seed)
    return planner.traffic.edge_seconds(snap["speed"])


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_dijkstra_astar_scipy_agree(planner, seed):
    g = planner.g
    w = _weights(planner, seed=seed)
    vmax = float(np.max(g.e_len / w))
    rnd = random.Random(seed)
    for _ in range(40):
        s, t = rnd.randrange(g.n), rnd.randrange(g.n)
        if s == t:
            continue
        p1, c1, settled_dj = R.dijkstra(g, w, s, t)
        p2, c2, settled_as = R.astar(g, w, s, t, g.heuristic_seconds(t, vmax))
        p3, c3 = R.scipy_path(g, w, s, t)
        assert c1 == pytest.approx(c3) and c2 == pytest.approx(c3)
        assert len(settled_as) <= len(settled_dj)   # A* never explores more than Dijkstra
        assert float(w[R.path_edges(g, p3)].sum()) == pytest.approx(c3)


def test_hand_computed_path():
    """Tiny 4-node graph where the answer can be checked by hand."""
    from roadnet.graph import RoadGraph
    from roadnet.osm import encode_coords
    pts = [(30.0, 76.0), (30.0, 76.01), (30.01, 76.0), (30.01, 76.01)]
    net = {"region": {}, "road_classes": ["residential"], "names": [],
           "nodes": {"lat": [round(p[0] * 1e6) for p in pts], "lon": [round(p[1] * 1e6) for p in pts]},
           "segments": {"u": [0, 0, 1, 2], "v": [1, 2, 3, 3], "oneway": [0, 0, 0, 0], "hw": [0] * 4,
                        "name": [-1] * 4, "maxspeed": [0] * 4, "lanes": [0] * 4,
                        "len": [1000, 1000, 1000, 1000],
                        "geom": [encode_coords([pts[a], pts[b]]) for a, b in [(0, 1), (0, 2), (1, 3), (2, 3)]]}}
    g = RoadGraph(net)
    w = np.ones(g.n_edge)
    w[g.edge_of[(0, 1)]] = 5          # 0->1->3 costs 5+1, 0->2->3 costs 1+1
    path, cost, _ = R.dijkstra(g, w, 0, 3)
    assert path == [0, 2, 3] and cost == 2


def test_fastest_not_slower_and_shortest_not_longer(planner):
    res = planner.plan(trip(planner))
    routes = {r["id"]: r for r in res["routes"]}
    fast = routes["fastest"]
    if "shortest" in routes:
        assert fast["minutes"] <= routes["shortest"]["minutes"] + 1e-9
        assert routes["shortest"]["km"] <= fast["km"] + 1e-9
        assert res["comparison"]["saved_min"] >= 0


def test_closing_a_road_reroutes(planner):
    res = planner.plan(trip(planner))
    used = [s["seg"] for s in res["routes"][0]["segments"]]
    blocked = max(used, key=lambda s: planner.g.seg_len[s])
    res2 = planner.plan(trip(planner, incidents={str(blocked): "closed"}))
    assert "error" not in res2
    assert blocked not in [s["seg"] for s in res2["routes"][0]["segments"]]
    assert res2["routes"][0]["minutes"] >= res["routes"][0]["minutes"] - 1e-9


def test_jam_never_makes_a_trip_faster(planner):
    res = planner.plan(trip(planner))
    seg = res["routes"][0]["segments"][len(res["routes"][0]["segments"]) // 2]["seg"]
    res2 = planner.plan(trip(planner, incidents={str(seg): "jam"}))
    assert res2["routes"][0]["minutes"] >= res["routes"][0]["minutes"] - 1e-9


def test_one_way_respected(planner):
    """No route ever drives a one-way segment against its direction."""
    g = planner.g
    w = _weights(planner)
    rnd = random.Random(7)
    for _ in range(30):
        s, t = rnd.randrange(g.n), rnd.randrange(g.n)
        if s == t:
            continue
        path, _ = R.scipy_path(g, w, s, t)
        for e in R.path_edges(g, path):
            seg = g.e_seg[e]
            if g.seg_oneway[seg] == 1:
                assert g.e_dir[e] == 1
            if g.seg_oneway[seg] == -1:
                assert g.e_dir[e] == -1


def test_steps_read_like_directions(planner):
    res = planner.plan(trip(planner))
    steps = res["routes"][0]["steps"]
    assert steps[0]["kind"] == "depart" and steps[-1]["kind"] == "arrive"
    total = sum(s["m"] for s in steps)
    assert total == pytest.approx(res["routes"][0]["km"] * 1000, rel=0.01)
    for a, b in zip(steps, steps[1:-1]):
        assert a["road"] != b["road"]          # a new step only when the road changes


def test_alternative_is_different(planner):
    res = planner.plan(trip(planner, hour=12))
    alts = [r for r in res["routes"] if r["id"] == "alternative"]
    if alts:
        a = {s["seg"] for s in alts[0]["segments"]}
        f = {s["seg"] for s in res["routes"][0]["segments"]}
        assert a != f
