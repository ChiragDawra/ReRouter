"""Same checks on the real downloaded network (skipped until scripts/fetch_network.py has run)."""
import random

import numpy as np
import pytest

from roadnet import router as R
from roadnet.service import Planner, network_path

pytestmark = pytest.mark.realnet
path = network_path("tricity")


@pytest.fixture(scope="module")
def real(engine):
    if not path.exists():
        pytest.skip("real network not downloaded yet: python scripts/fetch_network.py")
    from roadnet.osm import load_network_file
    return Planner(load_network_file(path), engine)


def test_real_network_size(real):
    s = real.g.summary()
    assert s["junctions"] > 5000 and s["road_km"] > 1000


def test_real_algorithms_agree(real):
    g = real.g
    snap = real.traffic.snapshot(18, "Rain", "Car", 1)
    w = real.traffic.edge_seconds(snap["speed"])
    vmax = float(np.max(g.e_len / w))
    rnd = random.Random(0)
    for _ in range(10):
        s, t = rnd.randrange(g.n), rnd.randrange(g.n)
        _, c1, _ = R.dijkstra(g, w, s, t)
        _, c2, _ = R.astar(g, w, s, t, g.heuristic_seconds(t, vmax))
        _, c3 = R.scipy_path(g, w, s, t)
        assert c1 == pytest.approx(c3) and c2 == pytest.approx(c3)


def test_real_landmark_trip(real):
    """Road distance must be longer than the straight line, and not absurdly so."""
    lm = real.landmarks
    if len(lm) < 2:
        pytest.skip("landmarks not found in OSM names")
    a, b = lm[0], lm[1]
    res = real.plan({"origin": {"lat": a["lat"], "lon": a["lon"]}, "destination": {"lat": b["lat"], "lon": b["lon"]},
                     "hour": 9, "day": 1, "weather": "Clear", "vehicle": "Car", "seed": 1, "incidents": {}})
    crow = R.haversine_m(a["lat"], a["lon"], b["lat"], b["lon"]) / 1000
    km = res["routes"][0]["km"]
    assert crow * 0.95 <= km <= crow * 2.5
