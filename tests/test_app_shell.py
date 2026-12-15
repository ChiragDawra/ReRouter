"""The installable-app files the pro UI needs."""


def test_service_worker_and_manifest(client):
    sw = client.get("/sw.js")
    assert sw.status_code == 200 and "javascript" in sw.mimetype and sw.headers["Cache-Control"] == "no-cache"
    man = client.get("/manifest.webmanifest")
    assert man.status_code == 200 and man.mimetype == "application/manifest+json"
    icons = man.get_json()["icons"]
    for ic in icons:
        assert client.get(ic["src"]).status_code == 200
    assert {"192x192", "512x512"} <= {ic["sizes"] for ic in icons}
    page = client.get("/").get_data(as_text=True)
    for needle in ('rel="manifest"', 'id="nav-sim"', 'data-m="arrive"', 'data-save="to"', 'href="/ops"'):
        assert needle in page
