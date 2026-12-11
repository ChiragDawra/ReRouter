"""The pages are served, and every element the script looks up exists in the page."""
import re
from pathlib import Path

STATIC = Path(__file__).resolve().parents[1] / "app" / "static"


def test_simple_page_is_home_and_dashboard_kept(client):
    home = client.get("/")
    assert home.status_code == 200 and b"/static/simple/simple.js" in home.data
    dash = client.get("/dashboard")
    assert dash.status_code == 200 and b"/static/simple/simple.js" not in dash.data
    for path in ("/static/simple/simple.js", "/static/simple/simple.css", "/static/vendor/leaflet.js"):
        assert client.get(path).status_code == 200, path


def test_simple_script_only_uses_elements_in_the_page():
    js = (STATIC / "simple" / "simple.js").read_text()
    html = (STATIC / "simple" / "index.html").read_text()
    used = set(re.findall(r'\$\("#([A-Za-z][\w-]*)"\)', js))
    used |= {f"{w}{suffix}" for w in ("from", "to") for suffix in ("", "-list")}
    missing = used - set(re.findall(r'id="([\w-]+)"', html))
    assert not missing, f"simple.js looks up ids that index.html lacks: {sorted(missing)}"
