"""Running ReRouter as a service: health check, request metrics and an ops page.

* GET /healthz  -> 200 when the models are loaded (and says whether the road network is there).
                   Docker, Render, Railway and Fly use this to know the app is up.
* GET /metrics  -> Prometheus text format: requests, errors and latency per endpoint, live reports,
                   trips logged and the calibration version. Point Grafana/Prometheus at it.
* GET /ops      -> a small page that shows the same numbers for a person (used in the demo).
Every request is also logged as one line: method, path, status and milliseconds.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path

from flask import Blueprint, Response, g, jsonify, request, send_from_directory

bp = Blueprint("ops", __name__)
log = logging.getLogger("rerouter")
STARTED = time.time()
BUCKETS = (0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0)
STATIC = Path(__file__).resolve().parent / "static"


class Metrics:
    def __init__(self):
        self.lock = threading.Lock()
        self.reset()

    def reset(self):
        self.count, self.errors, self.total, self.hist = {}, {}, {}, {}

    def observe(self, endpoint: str, status: int, secs: float):
        with self.lock:
            self.count[(endpoint, status)] = self.count.get((endpoint, status), 0) + 1
            if status >= 500:
                self.errors[endpoint] = self.errors.get(endpoint, 0) + 1
            self.total[endpoint] = self.total.get(endpoint, 0.0) + secs
            h = self.hist.setdefault(endpoint, [0] * (len(BUCKETS) + 1))
            for i, b in enumerate(BUCKETS):
                if secs <= b:
                    h[i] += 1
            h[-1] += 1

    def snapshot(self):
        with self.lock:
            per = {}
            for (ep, st), n in self.count.items():
                e = per.setdefault(ep, {"requests": 0, "errors": 0, "avg_ms": 0.0})
                e["requests"] += n
            for ep, e in per.items():
                e["errors"] = self.errors.get(ep, 0)
                e["avg_ms"] = round(self.total.get(ep, 0) / e["requests"] * 1000, 1) if e["requests"] else 0
            return per


METRICS = Metrics()


def _endpoint():
    rule = request.url_rule
    return rule.rule if rule is not None else "unmatched"


def install(app):
    """Hook request timing and logging into the Flask app."""
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")

    @app.before_request
    def _start():
        g._t0 = time.perf_counter()

    @app.after_request
    def _done(resp):
        t0 = getattr(g, "_t0", None)
        if t0 is not None and not request.path.startswith("/static"):
            secs = time.perf_counter() - t0
            METRICS.observe(_endpoint(), resp.status_code, secs)
            log.info("%s %s %s %.0fms", request.method, request.path, resp.status_code, secs * 1000)
            resp.headers["Server-Timing"] = f"app;dur={secs * 1000:.1f}"
        # Pages, scripts and styles: the browser must check for a newer copy every time (a cheap 304
        # when nothing changed). Without this, browsers guess a freshness time from Last-Modified and
        # can keep showing an old version of the app for hours after a git pull.
        if "Cache-Control" not in resp.headers and resp.mimetype in _NO_STORE_GUESS:
            resp.headers["Cache-Control"] = "no-cache"
        return resp

    app.register_blueprint(bp)


_NO_STORE_GUESS = {"text/html", "text/javascript", "application/javascript", "text/css",
                   "application/manifest+json"}


def _state():
    from engine import get_engine
    from roadnet.service import NetworkMissing, get_planner
    from roadnet.store import get_store
    out = {"models_loaded": False, "network": None, "calibration": None, "store": None}
    try:
        get_engine()
        out["models_loaded"] = True
    except Exception as err:  # noqa: BLE001
        out["models_error"] = str(err)[:200]
    try:
        pl = get_planner()
        out["network"] = {"region": pl.region.get("name"), "segments": int(pl.g.n_seg)}
        out["calibration"] = pl.calibration.summary()
    except NetworkMissing:
        out["network"] = None
    try:
        out["store"] = get_store().counts()
    except Exception as err:  # noqa: BLE001
        out["store_error"] = str(err)[:200]
    return out


@bp.get("/healthz")
def healthz():
    s = _state()
    ok = s["models_loaded"] and "store_error" not in s
    return jsonify({"status": "ok" if ok else "error", "uptime_s": round(time.time() - STARTED),
                    "network_loaded": s["network"] is not None, **s}), 200 if ok else 503


def _esc(v: str) -> str:
    return str(v).replace("\\", "\\\\").replace('"', '\\"')


@bp.get("/metrics")
def metrics():
    s = _state()
    lines = ["# HELP rerouter_requests_total Requests by endpoint and status",
             "# TYPE rerouter_requests_total counter"]
    with METRICS.lock:
        for (ep, st), n in sorted(METRICS.count.items()):
            lines.append(f'rerouter_requests_total{{endpoint="{_esc(ep)}",status="{st}"}} {n}')
        lines += ["# HELP rerouter_request_seconds Request latency", "# TYPE rerouter_request_seconds histogram"]
        for ep, h in sorted(METRICS.hist.items()):
            for b, n in zip(BUCKETS, h):
                lines.append(f'rerouter_request_seconds_bucket{{endpoint="{_esc(ep)}",le="{b}"}} {n}')
            lines.append(f'rerouter_request_seconds_bucket{{endpoint="{_esc(ep)}",le="+Inf"}} {h[-1]}')
            lines.append(f'rerouter_request_seconds_sum{{endpoint="{_esc(ep)}"}} {METRICS.total[ep]:.6f}')
            lines.append(f'rerouter_request_seconds_count{{endpoint="{_esc(ep)}"}} {h[-1]}')
    st = s.get("store") or {}
    cal = s.get("calibration") or {}
    lines += [
        "# TYPE rerouter_up gauge", f"rerouter_up {1 if s['models_loaded'] else 0}",
        "# TYPE rerouter_network_loaded gauge", f"rerouter_network_loaded {1 if s['network'] else 0}",
        "# TYPE rerouter_reports_live gauge", f"rerouter_reports_live {st.get('reports_live', 0)}",
        "# TYPE rerouter_reports_total counter", f"rerouter_reports_total {st.get('reports_total', 0)}",
        "# TYPE rerouter_trips_total counter", f"rerouter_trips_total {st.get('trips_total', 0)}",
        "# TYPE rerouter_calibration_version gauge", f"rerouter_calibration_version {cal.get('version', 0)}",
        "# TYPE rerouter_uptime_seconds gauge", f"rerouter_uptime_seconds {round(time.time() - STARTED)}",
    ]
    return Response("\n".join(lines) + "\n", mimetype="text/plain; version=0.0.4")


@bp.get("/api/v2/ops")
def ops_json():
    s = _state()
    from roadnet.store import get_store
    return jsonify({**s, "uptime_s": round(time.time() - STARTED), "endpoints": METRICS.snapshot(),
                    "reports": get_store().live_reports()[:50]})


@bp.get("/ops")
def ops_page():
    return send_from_directory(STATIC / "ops", "index.html")


@bp.get("/api/openapi.json")
def openapi():
    return send_from_directory(STATIC / "api", "openapi.json", mimetype="application/json")


@bp.get("/api/docs")
def api_docs():
    return send_from_directory(STATIC / "api", "index.html")
