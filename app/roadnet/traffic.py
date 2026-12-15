"""Travel time on every real road, driven by the CE-2 models.

speed(road) = free-flow speed of the road  x  ML factor(traffic, weather)

* free-flow speed: the road's OSM speed limit if tagged, else a typical speed for its class
  (national highway 70 km/h ... residential lane 25 km/h), capped for buses.
* ML factor: the CE-2 polynomial speed model's prediction for (traffic, weather) divided by its
  prediction for (Low, Clear). Example: High traffic in Fog -> 17.3 / 49.9 = 0.35, so a 60 km/h
  road is expected to move at about 21 km/h.
* traffic level per road: sampled from P(traffic | hour) measured in the 50,000-trip dataset.
  Big roads follow that distribution; small lanes are less likely to be congested. Jams are
  spatially clustered (neighbouring roads share a smooth "busyness" field), as in a real city.
  The same seed gives the same "day", so a demo is repeatable.
"""

from __future__ import annotations

import numpy as np

TRAFFIC = ["Low", "Medium", "High"]
WEATHERS = ["Clear", "Rain", "Fog"]
VEHICLES = {"Car": "Car", "Bike": "Bike", "Two-wheeler": "Bike", "Bus": "Bus"}

# Typical free-flow speed (km/h) by OpenStreetMap road class, Indian urban/peri-urban roads
FREE_FLOW = {
    "motorway": 90, "motorway_link": 50, "trunk": 70, "trunk_link": 45,
    "primary": 55, "primary_link": 40, "secondary": 45, "secondary_link": 35,
    "tertiary": 40, "tertiary_link": 30, "unclassified": 30, "residential": 25, "living_street": 12,
}
# How strongly a road class follows the city-wide traffic distribution (1 = fully)
CONGESTION_WEIGHT = {
    "motorway": 0.9, "motorway_link": 0.9, "trunk": 1.0, "trunk_link": 0.9,
    "primary": 1.0, "primary_link": 0.9, "secondary": 0.9, "secondary_link": 0.8,
    "tertiary": 0.75, "tertiary_link": 0.7, "unclassified": 0.55, "residential": 0.45, "living_street": 0.3,
}
INCIDENT_JAM_FACTOR = 0.5   # a reported jam: High traffic and half of that speed again


class TrafficModel:
    def __init__(self, graph, engine):
        self.g = graph
        self.engine = engine  # CE-2 engine: speed model, classifier, P(traffic | hour)
        classes = graph.road_classes
        self.seg_freeflow = np.array([FREE_FLOW.get(classes[h], 30) for h in graph.seg_hw], dtype=float)
        tagged = graph.seg_maxspeed > 0
        self.seg_freeflow[tagged] = np.minimum(graph.seg_maxspeed[tagged], self.seg_freeflow[tagged] * 1.4)
        self.seg_weight = np.array([CONGESTION_WEIGHT.get(classes[h], 0.5) for h in graph.seg_hw])
        mid_lat = (graph.lat[graph.seg_u] + graph.lat[graph.seg_v]) / 2
        mid_lon = (graph.lon[graph.seg_u] + graph.lon[graph.seg_v]) / 2
        self._mid = (mid_lat, mid_lon)
        self.base_speed = engine.predict_speed("Low", "Clear")
        self.factor = {(t, w): engine.predict_speed(t, w) / self.base_speed for t in TRAFFIC for w in WEATHERS}
        self._busy_cache: dict = {}
        self._class_groups = [np.where(graph.seg_hw == h)[0] for h in np.unique(graph.seg_hw)]

    # ------------------------------------------------------------------ helpers
    def factor_table(self, weather: str) -> dict:
        return {t: round(self.factor[(t, weather)], 4) for t in TRAFFIC}

    def class_probs(self, hour: int) -> np.ndarray:
        """P(Low, Medium, High) for every segment at this hour, adjusted by road class. Shape (n_seg, 3)."""
        p = self.engine.p_traffic_hour.loc[hour % 24][TRAFFIC].to_numpy(dtype=float)
        c = self.seg_weight
        high = p[2] * c
        med = p[1] * (0.5 + 0.5 * c)
        low = 1.0 - high - med
        return np.stack([low, med, high], axis=1)

    def _busyness(self, seed: int, hour: int) -> np.ndarray:
        """Uniform(0, 1) score per segment; high = busy. Smooth in space so jams cluster."""
        key = (seed, hour)
        if key in self._busy_cache:
            return self._busy_cache[key]
        lat, lon = self._mid
        rng = np.random.RandomState(1000 + seed)
        field = np.zeros_like(lat)
        for _ in range(8):  # sum of random plane waves, wavelengths 2-9 km
            k = rng.uniform(2, 9)
            theta = rng.uniform(0, np.pi)
            phase = rng.uniform(0, 2 * np.pi)
            proj = (lat * 111.2 * np.cos(theta) + lon * 96.0 * np.sin(theta))
            field += np.sin(2 * np.pi * proj / k + phase)
        noise = np.random.RandomState(seed * 97 + hour).normal(0, 1, len(lat))
        z = 0.75 * field / np.sqrt(4) + 0.65 * noise
        u = np.empty_like(z)
        for idx in self._class_groups:  # rank-transform within each road class -> exactly uniform
            ranks = z[idx].argsort().argsort()
            u[idx] = (ranks + 0.5) / len(idx)
        self._busy_cache[key] = u
        return u

    def sample_levels(self, hour: int, seed: int) -> np.ndarray:
        """Traffic level per segment: 0 Low, 1 Medium, 2 High."""
        probs = self.class_probs(hour)
        u = self._busyness(seed, hour)
        cut1 = probs[:, 0]
        cut2 = probs[:, 0] + probs[:, 1]
        return np.where(u < cut1, 0, np.where(u < cut2, 1, 2)).astype(np.int8)

    def vehicle_cap(self, freeflow: np.ndarray, vehicle: str) -> np.ndarray:
        if vehicle == "Bus":
            return np.minimum(freeflow, 60) * 0.9
        if vehicle == "Bike":
            return np.minimum(freeflow, 70)
        return freeflow

    # --------------------------------------------------------------- main API
    def snapshot(self, hour: int, weather: str, vehicle: str, seed: int, incidents: dict | None = None):
        """Sampled traffic for one moment. Returns per-segment levels, speeds (km/h) and an open mask."""
        incidents = incidents or {}
        levels = self.sample_levels(hour, seed).copy()
        ff = self.vehicle_cap(self.seg_freeflow, vehicle)
        fac = np.array([self.factor[(t, weather)] for t in TRAFFIC])
        extra = np.ones(self.g.n_seg)
        open_seg = np.ones(self.g.n_seg, dtype=bool)
        for seg, kind in incidents.items():
            seg = int(seg)
            if not 0 <= seg < self.g.n_seg:
                continue
            if kind == "closed":
                open_seg[seg] = False
            elif kind == "jam":
                levels[seg] = 2
                extra[seg] = INCIDENT_JAM_FACTOR
            elif kind in TRAFFIC:
                levels[seg] = TRAFFIC.index(kind)
        speed = ff * fac[levels] * extra
        return {"levels": levels, "speed": speed, "open": open_seg}

    def expected_speed(self, hour: int, weather: str, vehicle: str) -> np.ndarray:
        """Harmonic-mean speed over P(traffic | hour): length / speed gives the expected travel time."""
        probs = self.class_probs(hour)
        fac = np.array([self.factor[(t, weather)] for t in TRAFFIC])
        ff = self.vehicle_cap(self.seg_freeflow, vehicle)
        inv = (probs / fac[None, :]).sum(axis=1)
        return ff / inv

    def edge_seconds(self, seg_speed_kmh: np.ndarray) -> np.ndarray:
        g = self.g
        return g.e_len / (seg_speed_kmh[g.e_seg] / 3.6)

    def congestion_risk(self, level_share: dict, weather: str, vehicle: str, hour: int, day: int) -> float:
        """CE-2 classifier's P(speed < 25 km/h), averaged over the route's traffic mix."""
        total = sum(level_share.values()) or 1.0
        return float(sum(share / total * self.engine.congestion_probability(t, weather, vehicle, hour, day)
                         for t, share in level_share.items() if share > 0))
