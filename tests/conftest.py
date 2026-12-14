import os
import sys
import warnings
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "app"), str(ROOT / "tests" / "fixtures")]
warnings.filterwarnings("ignore", message=".*Trying to unpickle estimator.*")
os.environ["RER_DB"] = ":memory:"                          # never write the real data/rerouter.db in tests
os.environ["RER_ONLINE_SEARCH"] = "0"                    # tests never call Nominatim
os.environ["RER_CALIBRATION"] = str(ROOT / "tests" / "_no_calibration.json")  # start uncalibrated

from synthetic_city import REGION, make_overpass  # noqa: E402
from roadnet.osm import build_network, save_network  # noqa: E402


@pytest.fixture(scope="session")
def engine():
    from engine import get_engine
    return get_engine()


@pytest.fixture(scope="session")
def net():
    roads, pois = make_overpass(9)
    return build_network(roads, pois, REGION)


@pytest.fixture(scope="session")
def planner(net, engine):
    from roadnet.service import Planner
    return Planner(net, engine)


@pytest.fixture(scope="session")
def client(net, tmp_path_factory):
    path = tmp_path_factory.mktemp("net") / "synthetic.json.gz"
    save_network(net, path)
    os.environ["RER_NETWORK"] = str(path)
    from roadnet.service import get_planner
    get_planner.cache_clear()
    from server import app
    return app.test_client()


def landmark(planner, name):
    lm = next(l for l in planner.landmarks if l["short"] == name)
    return {"lat": lm["lat"], "lon": lm["lon"]}


def trip(planner, **kw):
    base = dict(origin=landmark(planner, "Chitkara University"), destination=landmark(planner, "ISBT Sector 43"),
                hour=18, minute=0, day=2, weather="Rain", vehicle="Car", seed=1, incidents={})
    base.update(kw)
    return base


def pytest_configure(config):
    config.addinivalue_line("markers", "realnet: runs on the downloaded real road network (data/network/)")


@pytest.fixture()
def store():
    """A fresh, empty shared store for one test."""
    from roadnet.store import Store, set_store
    st = Store(":memory:")
    set_store(st)
    yield st
    set_store(Store(":memory:"))
