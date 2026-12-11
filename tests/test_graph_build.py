"""Turning OpenStreetMap ways into a routable graph."""
import numpy as np

from roadnet.graph import RoadGraph
from roadnet.osm import decode_coords, encode_coords, oneway_flag, parse_maxspeed


def test_oneway_rules():
    assert oneway_flag({"oneway": "yes"}) == 1
    assert oneway_flag({"oneway": "-1"}) == -1
    assert oneway_flag({"junction": "roundabout"}) == 1
    assert oneway_flag({"highway": "motorway"}) == 1
    assert oneway_flag({"highway": "motorway", "oneway": "no"}) == 0
    assert oneway_flag({"highway": "residential"}) == 0


def test_maxspeed_parsing():
    assert parse_maxspeed("50") == 50
    assert parse_maxspeed("40 km/h") == 40
    assert round(parse_maxspeed("30 mph")) == 48
    assert parse_maxspeed("IN:urban") == 0
    assert parse_maxspeed(None) == 0


def test_geometry_round_trip():
    pts = [(30.70001, 76.75002), (30.70412, 76.75893), (30.69999, 76.74)]
    back = decode_coords(encode_coords(pts))
    assert np.allclose(back, pts, atol=1e-5)


def test_island_and_dead_end_removed(net):
    g = RoadGraph(net)
    names = {g.seg_name_str(s) for s in range(g.n_seg)}
    assert "Island Road" not in names      # not connected at all
    assert "Dead End" not in names         # one-way into a dead end: can't get back out


def test_strongly_connected(net):
    """Every junction can reach every other junction (so any trip has a route)."""
    from scipy.sparse.csgraph import connected_components
    g = RoadGraph(net)
    n, _ = connected_components(g.csr(g.e_len), directed=True, connection="strong")
    assert n == 1


def test_no_parallel_edges_or_loops(net):
    g = RoadGraph(net)
    pairs = list(zip(g.e_from.tolist(), g.e_to.tolist()))
    assert len(pairs) == len(set(pairs))
    assert all(a != b for a, b in pairs)
    assert "Crescent" in {g.seg_name_str(s) for s in range(g.n_seg)}        # kept, split in two
    assert "Fountain Chowk" in {g.seg_name_str(s) for s in range(g.n_seg)}  # loop kept, split


def test_oneway_streets_have_one_direction(net):
    g = RoadGraph(net)
    for s in range(g.n_seg):
        n_dirs = int((g.e_seg == s).sum())
        assert n_dirs == (1 if g.seg_oneway[s] != 0 else 2)


def test_back_road_runs_backwards(net):
    """oneway=-1 means traffic flows against the way's drawing direction."""
    g = RoadGraph(net)
    segs = [s for s in range(g.n_seg) if g.seg_name_str(s) == "Back Road"]
    for s in segs:
        e = np.where(g.e_seg == s)[0]
        assert len(e) == 1 and g.e_dir[e[0]] == -1


def test_lengths_are_real_distances(net):
    g = RoadGraph(net)
    # junction spacing in the fixture is ~400 m; shape points add a little
    main = [g.seg_len[s] for s in range(g.n_seg) if g.seg_name_str(s).startswith("Sector Road")]
    assert 380 < np.median(main) < 470
