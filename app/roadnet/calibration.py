"""Learning from finished trips: a per-hour correction on top of the CE-2 models.

The CE-2 regression was trained once, on the synthetic dataset. A real product keeps learning from
what its users actually experience. Every finished trip gives one data point: predicted minutes vs
actual minutes. scripts/retrain.py fits, for each hour of the day, how much slower or faster real
trips were than predicted, and writes models/calibration.json. The server picks the new file up
automatically and multiplies its travel times by that hour's factor.

Few trips -> the factor stays close to 1 (shrinkage), so a handful of odd trips cannot swing routes.
"""

from __future__ import annotations

import json
import math
import os
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SHRINK = 10          # trips needed before an hour's own data counts as much as the overall average
CLIP = (0.6, 1.8)    # never trust a correction outside this range


def calib_path() -> Path:
    return Path(os.environ.get("RER_CALIBRATION") or ROOT / "models" / "calibration.json")


def _median(xs):
    s = sorted(xs)
    n = len(s)
    return (s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2) if n else 1.0


def fit(trips, version: int = 1) -> dict:
    """trips: dicts with hour, predicted_min, actual_min. Returns the calibration as a dict."""
    rows = [t for t in trips if t.get("predicted_min", 0) > 0.5 and 0 < t.get("actual_min", 0) < 600]
    rows.sort(key=lambda t: t.get("created", 0))
    ratios = [math.log(t["actual_min"] / t["predicted_min"]) for t in rows]   # log: 2x slower ~ 2x faster
    g = _median(ratios) if ratios else 0.0
    g = len(ratios) / (len(ratios) + SHRINK) * g
    by_hour = {}
    for h in range(24):
        hr = [r for r, t in zip(ratios, rows) if t.get("hour") == h]
        val = (len(hr) * _median(hr) + SHRINK * g) / (len(hr) + SHRINK) if hr else g
        by_hour[str(h)] = round(min(max(math.exp(val), CLIP[0]), CLIP[1]), 4)

    def mae(sample, table):
        if not sample:
            return None
        return round(sum(abs(t["predicted_min"] * table.get(str(t.get("hour")), 1.0) - t["actual_min"])
                         for t in sample) / len(sample), 3)

    # honest check: fit on the older 80%, score on the newest 20% of trips
    holdout = None
    if len(rows) >= 10:
        cut = int(len(rows) * 0.8)
        trained = fit(rows[:cut], version) if cut >= 5 else None
        if trained:
            test = rows[cut:]
            holdout = {"trips": len(test), "mae_before_min": mae(test, {}), "mae_after_min": mae(test, trained["by_hour"])}
    return {
        "version": version, "trained_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "trips": len(rows), "overall_factor": round(math.exp(g), 4), "by_hour": by_hour,
        "mae_before_min": mae(rows, {}), "mae_after_min": mae(rows, by_hour), "holdout": holdout,
    }


class Calibration:
    """Reads models/calibration.json and reloads it when the file changes."""

    def __init__(self, path: Path | None = None):
        self.path = Path(path or calib_path())
        self._mtime = None
        self.data = None
        self.refresh()

    def refresh(self):
        try:
            m = self.path.stat().st_mtime
        except OSError:
            self.data, self._mtime = None, None
            return
        if m != self._mtime:
            try:
                self.data = json.loads(self.path.read_text())
                self._mtime = m
            except (OSError, ValueError):
                self.data = None

    def factor(self, hour: int) -> float:
        self.refresh()
        if not self.data:
            return 1.0
        return float(self.data.get("by_hour", {}).get(str(hour), 1.0))

    def summary(self):
        self.refresh()
        if not self.data:
            return {"active": False, "note": "No calibration yet: travel times come from the CE-2 models alone."}
        d = {k: v for k, v in self.data.items() if k != "by_hour"}
        return {"active": True, **d, "by_hour": self.data.get("by_hour")}
