"""A small made-up city in Overpass API format, for tests (no internet needed).

It deliberately contains the awkward cases a real OSM download has: shape points between
junctions, one-way streets (both `yes` and `-1`), a roundabout-style loop, two roads joining the
same pair of junctions, a dead-end one-way spur (not strongly connected) and a separate island.
"""

from __future__ import annotations

LAT0, LON0 = 30.70, 76.75
DLAT, DLON = 0.0036, 0.0042  # about 400 m between junctions


def make_overpass(n: int = 9):
    nodes = {}
    next_id = [1]

    def node(lat, lon):
        nid = next_id[0]
        next_id[0] += 1
        nodes[nid] = (round(lat, 7), round(lon, 7))
        return nid

    grid = [[node(LAT0 + i * DLAT, LON0 + j * DLON) for j in range(n)] for i in range(n)]
    ways = []

    def way(ids, tags):
        ways.append({"type": "way", "id": 1000 + len(ways), "nodes": ids,
                     "geometry": [{"lat": nodes[i][0], "lon": nodes[i][1]} for i in ids], "tags": tags})

    def line(cells):
        """Ids along a grid line, with a shape point between each pair of junctions."""
        ids = []
        for k, (i, j) in enumerate(cells):
            if k:
                pi, pj = cells[k - 1]
                ids.append(node(LAT0 + (pi + i) / 2 * DLAT + 0.0002, LON0 + (pj + j) / 2 * DLON + 0.0002))
            ids.append(grid[i][j])
        return ids

    for i in range(n):  # east-west roads
        if i % 4 == 0:
            tags = {"highway": "primary", "name": f"Sector Road {i // 4 + 1}", "maxspeed": "60"}
        elif i == 1:
            tags = {"highway": "residential", "name": "One Way Lane", "oneway": "yes"}
        else:
            tags = {"highway": "residential", "name": f"Street {i}"}
        way(line([(i, j) for j in range(n)]), tags)
    for j in range(n):  # north-south roads
        if j == 4:
            tags = {"highway": "trunk", "name": "Madhya Marg", "ref": "NH 5", "lanes": "4"}
        elif j == 2:
            tags = {"highway": "tertiary", "name": "Back Road", "oneway": "-1"}
        else:
            tags = {"highway": "residential", "name": f"Avenue {j}"}
        way(line([(i, j) for i in range(n)]), tags)

    # Parallel road between two neighbouring junctions (must not confuse path reconstruction)
    a, b = grid[3][5], grid[3][6]
    bend = node(LAT0 + 3 * DLAT + 0.0012, LON0 + 5.5 * DLON)
    way([a, bend, b], {"highway": "residential", "name": "Crescent"})
    # Closed loop starting and ending at one junction (roundabout)
    c = grid[6][6]
    r1 = node(LAT0 + 6 * DLAT + 0.0006, LON0 + 6 * DLON + 0.0006)
    r2 = node(LAT0 + 6 * DLAT + 0.0012, LON0 + 6 * DLON)
    r3 = node(LAT0 + 6 * DLAT + 0.0006, LON0 + 6 * DLON - 0.0006)
    way([c, r1, r2, r3, c], {"highway": "tertiary", "junction": "roundabout", "name": "Fountain Chowk"})
    # One-way dead end: can be entered but never left -> dropped by the strong-component step
    spur = node(LAT0 - DLAT, LON0)
    way([grid[0][0], spur], {"highway": "residential", "oneway": "yes", "name": "Dead End"})
    # Island far away
    x1 = node(LAT0 + 0.2, LON0 + 0.2)
    x2 = node(LAT0 + 0.201, LON0 + 0.2)
    way([x1, x2], {"highway": "residential", "name": "Island Road"})
    # Not drivable: must be ignored by the download filter (kept here to prove build_network copes)
    roads = {"elements": ways}

    pois = {"elements": [
        {"type": "node", "id": 1, "lat": LAT0 + 0.1 * DLAT, "lon": LON0 + 0.2 * DLON,
         "tags": {"name": "Chitkara University", "amenity": "university"}},
        {"type": "way", "id": 2, "center": {"lat": LAT0 + 8 * DLAT, "lon": LON0 + 8 * DLON},
         "tags": {"name": "ISBT Sector 43", "amenity": "bus_station"}},
        {"type": "node", "id": 3, "lat": LAT0 + 4 * DLAT, "lon": LON0 + 7 * DLON,
         "tags": {"name": "Elante Mall", "shop": "mall"}},
        {"type": "node", "id": 4, "lat": LAT0 + 2 * DLAT, "lon": LON0 + 2 * DLON,
         "tags": {"name": "Sector 1", "place": "suburb"}},
        {"type": "node", "id": 5, "lat": LAT0 + 6 * DLAT, "lon": LON0 + 6 * DLON,
         "tags": {"name": "Sector 9", "place": "suburb"}},
    ]}
    return roads, pois


REGION = {"key": "synthetic", "name": "Test town", "bbox": [LAT0 - 0.01, LON0 - 0.01, LAT0 + 0.21, LON0 + 0.21],
          "center": [LAT0 + 4 * DLAT, LON0 + 4 * DLON], "zoom": 14, "timezone": "Asia/Kolkata",
          "landmarks": [["Chitkara University"], ["ISBT Sector 43"], ["Elante Mall"], ["Nowhere Place"]]}
