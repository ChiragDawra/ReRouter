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

from roadnet.osm import (OverpassError, build_network, download_tiled, pois_query, roads_query,  # noqa: E402
                         save_network)
from roadnet.regions import DEFAULT_REGION, REGIONS  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--region", default=DEFAULT_REGION, choices=sorted(REGIONS))
    ap.add_argument("--bbox", nargs=4, type=float, metavar=("SOUTH", "WEST", "NORTH", "EAST"))
    ap.add_argument("--name", help="display name for a custom --bbox")
    ap.add_argument("--key", help="file name for a custom --bbox")
    ap.add_argument("--from-raw", action="store_true", help="rebuild from data/osm/ without downloading")
    ap.add_argument("--tile", type=float, default=0.12,
                    help="download in tiles of this many degrees (smaller = more, lighter requests; default 0.12)")
    ap.add_argument("--roads-json", help="use an Overpass JSON file you exported yourself (e.g. from overpass-turbo)")
    ap.add_argument("--places-json", help="same, for named places (optional)")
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

    def load(path):
        opener = gzip.open if str(path).endswith(".gz") else open
        with opener(path, "rt", encoding="utf-8") as f:
            return json.load(f)

    if args.from_raw:
        roads, pois = load(roads_file), load(pois_file)
    elif args.roads_json:
        roads = load(args.roads_json)
        pois = load(args.places_json) if args.places_json else {"elements": []}
    else:
        tiles = raw_dir / "tiles"
        print(f"Downloading roads for {region['name']} {region['bbox']} from OpenStreetMap, tile by tile.")
        print("  Finished tiles are saved, so if it stops you can run the same command again to resume.")
        t = time.time()
        try:
            roads = download_tiled(roads_query, region["bbox"], tiles, f"{key}_roads", args.tile)
            print(f"  {len(roads['elements']):,} road ways in {time.time() - t:.0f}s")
            print("Downloading named places...")
            pois = download_tiled(pois_query, region["bbox"], tiles, f"{key}_places", args.tile * 2)
            print(f"  {len(pois['elements']):,} places")
        except OverpassError as err:
            print(f"\n{err}\n")
            print("What to try: run the same command again in a few minutes (finished tiles are kept),")
            print("or use smaller tiles with --tile 0.06, or check that your network allows overpass-api.de.")
            sys.exit(1)
        for path, data in ((roads_file, roads), (pois_file, pois)):
            with gzip.open(path, "wt") as f:
                json.dump(data, f)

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
