"""Shared state for a running ReRouter server, kept in one SQLite file (data/rerouter.db by default).

* reports: road problems drivers report (jam, closed). Every user sees them, and every route plan
  takes them into account until they expire or are cleared. This is the crowd-sourced layer that
  products like Waze rely on, on top of the ML traffic model.
* trips:   finished trips, with the time ReRouter predicted and the time the trip actually took.
           scripts/retrain.py learns a correction from them (see roadnet/calibration.py).

SQLite needs no server and ships with Python. For many users at once, the same schema moves to
PostgreSQL unchanged.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REPORT_TTL = {"jam": 2 * 3600, "closed": 6 * 3600}   # seconds a report stays live unless confirmed
CONFIRM_EXTENDS = 3600                                 # each confirmation keeps it live an hour longer
MAX_REPORTS_PER_CLIENT_HOUR = 30

SCHEMA = """
CREATE TABLE IF NOT EXISTS reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    seg INTEGER NOT NULL, kind TEXT NOT NULL, lat REAL, lon REAL, road TEXT,
    created REAL NOT NULL, expires REAL NOT NULL, confirms INTEGER NOT NULL DEFAULT 0,
    cleared REAL, client TEXT
);
CREATE INDEX IF NOT EXISTS reports_live ON reports (expires, cleared);
CREATE TABLE IF NOT EXISTS trips (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created REAL NOT NULL, hour INTEGER, day INTEGER, weather TEXT, vehicle TEXT,
    km REAL, predicted_min REAL NOT NULL, actual_min REAL NOT NULL, source TEXT, segs TEXT
);
"""


def db_path() -> Path:
    return Path(os.environ.get("RER_DB") or ROOT / "data" / "rerouter.db")


class Store:
    def __init__(self, path: Path | str | None = None):
        self.path = str(path or db_path())
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(self.path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(SCHEMA)
        self._db.commit()
        self.version = 0  # bumps on every change, so route caches know when to refresh

    def _exec(self, sql, args=()):
        with self._lock:
            cur = self._db.execute(sql, args)
            self._db.commit()
            return cur

    def _query(self, sql, args=()):
        with self._lock:
            return [dict(r) for r in self._db.execute(sql, args).fetchall()]

    # ------------------------------------------------------------------ reports
    def add_report(self, seg: int, kind: str, lat=None, lon=None, road="", client="", now=None):
        now = now or time.time()
        if kind not in REPORT_TTL:
            raise ValueError(f"kind must be one of {sorted(REPORT_TTL)}")
        if client:
            recent = self._query("SELECT COUNT(*) AS n FROM reports WHERE client=? AND created>?", (client, now - 3600))
            if recent[0]["n"] >= MAX_REPORTS_PER_CLIENT_HOUR:
                raise PermissionError("Too many reports from this device in the last hour")
        live = self._query("SELECT * FROM reports WHERE seg=? AND kind=? AND cleared IS NULL AND expires>?",
                           (seg, kind, now))
        if live:  # same problem already reported: count it as a confirmation
            r = live[0]
            self._exec("UPDATE reports SET confirms=confirms+1, expires=MAX(expires, ?) WHERE id=?",
                       (now + CONFIRM_EXTENDS, r["id"]))
            self.version += 1
            return {**self.get_report(r["id"], now), "merged": True}
        cur = self._exec("INSERT INTO reports (seg, kind, lat, lon, road, created, expires, client) VALUES (?,?,?,?,?,?,?,?)",
                         (seg, kind, lat, lon, road, now, now + REPORT_TTL[kind], client))
        self.version += 1
        return {**self.get_report(cur.lastrowid, now), "merged": False}

    def get_report(self, rid, now=None):
        rows = self._query("SELECT * FROM reports WHERE id=?", (rid,))
        return self._public(rows[0], now) if rows else None

    def clear_report(self, rid, now=None):
        cur = self._exec("UPDATE reports SET cleared=? WHERE id=? AND cleared IS NULL", (now or time.time(), rid))
        self.version += 1
        return cur.rowcount > 0

    def live_reports(self, now=None):
        now = now or time.time()
        rows = self._query("SELECT * FROM reports WHERE cleared IS NULL AND expires>? ORDER BY created DESC", (now,))
        return [self._public(r, now) for r in rows]

    def live_incidents(self, now=None) -> dict:
        """{segment id: kind} for the router; a closure wins over a jam on the same road."""
        out = {}
        for r in self.live_reports(now):
            if out.get(str(r["seg"])) != "closed":
                out[str(r["seg"])] = r["kind"]
        return out

    @staticmethod
    def _public(r, now=None):
        now = now or time.time()
        return {"id": r["id"], "seg": r["seg"], "kind": r["kind"], "lat": r["lat"], "lon": r["lon"],
                "road": r["road"] or "", "confirms": r["confirms"], "created": r["created"],
                "age_min": round((now - r["created"]) / 60, 1),
                "expires_in_min": round((r["expires"] - now) / 60, 1), "cleared": r["cleared"] is not None}

    # ------------------------------------------------------------------ trips
    def add_trip(self, *, predicted_min, actual_min, hour, day, weather, vehicle, km=None, source="app", segs=None,
                 now=None):
        cur = self._exec(
            "INSERT INTO trips (created, hour, day, weather, vehicle, km, predicted_min, actual_min, source, segs) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (now or time.time(), hour, day, weather, vehicle, km, predicted_min, actual_min, source,
             json.dumps(segs or [])))
        return cur.lastrowid

    def trips(self, limit=100000):
        return self._query("SELECT * FROM trips ORDER BY id DESC LIMIT ?", (limit,))

    def counts(self):
        r = self._query("SELECT (SELECT COUNT(*) FROM reports) AS reports_total, "
                        "(SELECT COUNT(*) FROM trips) AS trips_total")[0]
        r["reports_live"] = len(self.live_reports())
        return r


_store = None
_store_lock = threading.Lock()


def get_store() -> Store:
    global _store
    with _store_lock:
        if _store is None:
            _store = Store()
        return _store


def set_store(store: Store):
    """For tests: swap in a fresh store (e.g. Store(':memory:'))."""
    global _store
    _store = store
