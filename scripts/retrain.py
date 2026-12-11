"""Learn a travel-time correction from finished trips and publish it to the running server.

    python scripts/retrain.py                       # real trips only (GPS navigation)
    python scripts/retrain.py --include-simulated   # also trips from "Simulate drive" (demo only)
    python scripts/retrain.py --dry-run             # show what would change, write nothing

Writes models/calibration.json (the previous one is kept as models/calibration.v<N>.json).
The server notices the new file on its next request: no restart needed.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from roadnet.calibration import calib_path, fit  # noqa: E402
from roadnet.store import Store, db_path  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--include-simulated", action="store_true")
    ap.add_argument("--min-trips", type=int, default=5)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    trips = Store(db_path()).trips()
    if not args.include_simulated:
        trips = [t for t in trips if t["source"] != "simulated"]
    print(f"{len(trips)} usable trips in {db_path().relative_to(ROOT) if db_path().is_relative_to(ROOT) else db_path()}")
    if len(trips) < args.min_trips:
        print(f"Need at least {args.min_trips} trips to retrain. Nothing changed.")
        return 1
    out = calib_path()
    old = json.loads(out.read_text()) if out.exists() else None
    new = fit(trips, version=(old or {}).get("version", 0) + 1)
    print(f"Overall: real trips took {new['overall_factor']:.2f}x the predicted time")
    print(f"Error on all trips: {new['mae_before_min']} min before -> {new['mae_after_min']} min after")
    if new["holdout"]:
        h = new["holdout"]
        print(f"Error on the newest {h['trips']} trips (not used for fitting): "
              f"{h['mae_before_min']} min before -> {h['mae_after_min']} min after")
    if args.dry_run:
        print("Dry run: nothing written.")
        return 0
    if old:
        shutil.copy(out, out.with_name(f"calibration.v{old.get('version', 0)}.json"))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(new, indent=2))
    print(f"Wrote {out.name} version {new['version']}. The running server uses it from its next request.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
