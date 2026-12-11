"""Download the real road network for a region from OpenStreetMap (run once, needs internet).

    python scripts/fetch_network.py                 # Chandigarh Tricity + Rajpura (default)
    python scripts/fetch_network.py --region chandigarh
    python scripts/fetch_network.py --bbox 30.70 76.74 30.76 76.81 --name "Sector 17 area" --key s17

Writes data/network/<key>.json.gz (and keeps the raw download in data/osm/). After this the app
works without internet, apart from the background map tiles and live weather.
"""

from __future__ import annotations

import argparse
import gzip
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from roadnet.osm import build_network, overpass_query, pois_query, roads_query, save_network  # noqa: E402
from roadnet.regions import DEFAULT_REGION, REGIONS  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--region", default=DEFAULT_REGION, choices=sorted(REGIONS))
    ap.add_argument("--bbox", nargs=4, type=float, metavar=("SOUTH", "WEST", "NORTH", "EAST"))
    ap.add_argument("--name", help="display name for a custom --bbox")
    ap.add_argument("--key", help="file name for a custom --bbox")
    ap.add_argument("--from-raw", action="store_true", help="rebuild from data/osm/ without downloading")
    args = ap.parse_args()

    if args.bbox:
        key = args.key or "custom"
        s, w, n, e = args.bbox
        region = {"key": key, "name": args.name or key, "bbox": list(args.bbox),
                  "center": [(s + n) / 2, (w + e) / 2], "zoom": 13, "timezone": "Asia/Kolkata", "landmarks": []}
    else:
        key = args.region
        region = {"key": key, **REGIONS[key]}

    raw_dir = ROOT / "data" / "osm"
    raw_dir.mkdir(parents=True, exist_ok=True)
    roads_file, pois_file = raw_dir / f"{key}_roads.json.gz", raw_dir / f"{key}_places.json.gz"

    if args.from_raw:
        with gzip.open(roads_file, "rt") as f:
            roads = json.load(f)
        with gzip.open(pois_file, "rt") as f:
            pois = json.load(f)
    else:
        print(f"Downloading roads for {region['name']} {region['bbox']} from OpenStreetMap (1-3 min)...")
        t = time.time()
        roads = overpass_query(roads_query(region["bbox"]))
        print(f"  {len(roads.get('elements', [])):,} road ways in {time.time() - t:.0f}s")
        with gzip.open(roads_file, "wt") as f:
            json.dump(roads, f)
        print("Downloading named places...")
        pois = overpass_query(pois_query(region["bbox"]))
        print(f"  {len(pois.get('elements', [])):,} places")
        with gzip.open(pois_file, "wt") as f:
            json.dump(pois, f)

    print("Building the routable graph...")
    net = build_network(roads, pois, region)
    out = ROOT / "data" / "network" / f"{key}.json.gz"
    save_network(net, out)
    seg = net["segments"]
    km = sum(seg["len"]) / 1000
    print(f"Saved {out.relative_to(ROOT)}: {len(net['nodes']['lat']):,} junctions, "
          f"{len(seg['u']):,} road segments, {km:,.0f} km of road, {len(net['pois']):,} places "
          f"({out.stat().st_size / 1e6:.1f} MB)")
    print("Next: python app/server.py  then open http://127.0.0.1:8050")


if __name__ == "__main__":
    main()
