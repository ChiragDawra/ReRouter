"""The CE-2 models drive the speed of every real road."""
import numpy as np
import pytest

from roadnet.traffic import TRAFFIC, WEATHERS


def test_ml_factor_monotonic(planner):
    f = planner.traffic.factor
    for w in WEATHERS:
        assert f[("Low", w)] > f[("Medium", w)] > f[("High", w)]
    for t in TRAFFIC:
        assert f[(t, "Clear")] > f[(t, "Rain")] > f[(t, "Fog")]
    assert f[("Low", "Clear")] == pytest.approx(1.0)


def test_factor_matches_saved_model(planner, engine):
    """High traffic in fog: 17.3 / 49.9 km/h from the CE-2 polynomial model."""
    assert planner.traffic.factor[("High", "Fog")] == pytest.approx(
        engine.predict_speed("High", "Fog") / engine.predict_speed("Low", "Clear"))


def test_sampler_follows_data_on_main_roads(planner, engine):
    """On the biggest roads the share of Low/Medium/High equals P(traffic | hour) from the dataset."""
    tm = planner.traffic
    arterial = tm.seg_weight == 1.0
    for hour in (9, 13, 18):
        shares = np.zeros(3)
        for seed in range(1, 41):
            lv = tm.sample_levels(hour, seed)[arterial]
            shares += np.bincount(lv, minlength=3) / len(lv)
        shares /= 40
        expected = engine.p_traffic_hour.loc[hour][TRAFFIC].to_numpy()
        assert np.allclose(shares, expected, atol=0.08), (hour, shares, expected)


def test_peak_hour_is_slower(planner):
    tm = planner.traffic
    off = tm.expected_speed(13, "Clear", "Car")
    peak = tm.expected_speed(18, "Clear", "Car")
    assert (peak <= off + 1e-9).all() and peak.mean() < off.mean()


def test_same_seed_same_day(planner):
    tm = planner.traffic
    assert (tm.sample_levels(9, 5) == tm.sample_levels(9, 5)).all()
    assert (tm.sample_levels(9, 5) != tm.sample_levels(9, 6)).any()


def test_bus_is_capped(planner):
    tm = planner.traffic
    assert tm.vehicle_cap(np.array([90.0]), "Bus")[0] <= 60


def test_speed_limit_used_when_tagged(planner):
    g = planner.g
    tagged = np.where(g.seg_maxspeed > 0)[0]
    assert len(tagged)
    assert np.all(planner.traffic.seg_freeflow[tagged] <= g.seg_maxspeed[tagged] + 1e-9)
