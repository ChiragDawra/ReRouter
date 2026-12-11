"""The installable-app files the simple UI needs."""


def test_service_worker_and_manifest(client):
    sw = client.get("/sw.js")
    assert sw.status_code == 200 and "javascript" in sw.mimetype
    man = client.get("/manifest.webmanifest")
    assert man.status_code == 200 and man.mimetype == "application/manifest+json"
    for ic in man.get_json()["icons"]:
        assert client.get(ic["src"]).status_code == 200
    page = client.get("/").get_data(as_text=True)
    for needle in ('rel="manifest"', 'id="report-road"', 'id="recent"', 'href="/ops"'):
        assert needle in page
