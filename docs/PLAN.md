# ReRouter on real roads: build plan

Goal: turn ReRouter from a demo on 8 synthetic K-Means zones into a route planner that runs on
the **real road network of Chandigarh Tricity + Rajpura (Chitkara University)**, so the viva demo
shows real roads, real road names and real places, while the ML models from CE-2 still decide
which route is fastest.

## 1. What exists today (CE-2)

| Part | Today | Limitation for a live demo |
|---|---|---|
| Data | AetherGrid CSV, 50,000 synthetic trips (coordinates sit around 24.7 N, 67.4 E) | Not tied to any real road |
| Speed model | Polynomial regression, traffic × weather, R² 0.600 | Fine; it predicts a speed *level* |
| Congestion model | Balanced logistic regression, recall 0.90 | Fine |
| Road graph | 8 K-Means zone centres, each linked to 4 neighbours, haversine × 1.3 | Not a road network; no road names, no one-ways |
| Routing | Dijkstra (distance vs ML time) + Q-learning | Correct, but on 8 nodes |
| UI | Flask + Leaflet dashboard with 4 tabs | Picks "Zone 1 → Zone 7", not places |
| Tests | None | Nothing proves the router is correct |

## 2. Target architecture

```
OpenStreetMap (Overpass API)            Open-Meteo (free, no key)
        │  scripts/fetch_network.py              │  live weather → Clear / Rain / Fog
        ▼                                         ▼
data/network/<region>.json.gz  ──►  app/roadnet/graph.py  ──►  RoadGraph (directed, one-ways, ~40k junctions)
  (cached, so the demo runs offline)                │
                                                    ▼
  CE-2 models (models/*.joblib) ──► app/roadnet/traffic.py
      speed = free-flow speed of the road (OSM maxspeed / road class)
              × ML factor  speed_model(traffic, weather) / speed_model(Low, Clear)
      traffic level per road ~ P(traffic | hour) learned from the dataset, weighted by road class
                                                    │
                                                    ▼
                                    app/roadnet/router.py
      Dijkstra (own implementation, for the viva) + A* (haversine heuristic)
      SciPy csgraph Dijkstra (fast path) — tests prove all three agree
      Alternatives (penalty method), turn-by-turn steps, road closures / jams
                                                    │
                                                    ▼
                         Flask API /api/v2/*  ──►  UI (two branches)
```

### Honest framing for the viva
* **Real:** roads, junctions, one-way rules, road names, speed limits / road classes, places, live weather.
* **Learned (CE-2 ML):** how traffic level and weather slow a road down; how likely each traffic level is at each hour.
* **Simulated:** today's traffic level on each road is *sampled* from the learned P(traffic | hour),
  because live traffic feeds (Google, TomTom, HERE) need paid keys. The code has one function to
  swap in a live feed later (see §6).
* The AetherGrid model used lat/lon, but their coefficients are ~0.08 km/h or less (see `ce2_results.json`),
  so the model transfers to another city: what it really learned is the traffic × weather effect.

## 3. Branches

| Branch | Built from | What it holds | Who it is for |
|---|---|---|---|
| `feature/real-road-network` | `main` | Road network pipeline, routing engine, API v2, tests, docs. UI unchanged. | Base for both |
| `ui/pro` | `feature/real-road-network` | New map-first commuter UI (below) | Chirag's viva |
| `ui/simple` | `feature/real-road-network` | Existing tab dashboard, rewired to real roads with place dropdowns | Friend's version |

Nothing is merged into `main`; Chirag reviews and merges.

## 4. UI plan

References studied: Google Maps' 2025 directions redesign (big colour-coded duration, "Arrive 9:42"
line, one-line context such as "Fastest route despite the usual traffic"), the Citymapper critique
(compare options side by side with time and cost, clear current state, closures must change the route),
Android Auto route preview (few options, clearly labelled).

### `ui/pro` (map-first, use-case driven)
Use case: *"I'm at Chitkara at 5:30 PM and it's raining — which way to ISBT 43, and should I leave now?"*

* Full-screen real map; floating panel on desktop, bottom sheet on phone.
* From / To search over real places (offline search on OSM names), quick chips (Chitkara University,
  ISBT 43, Elante Mall, PGIMER, Airport…), click-on-map, "use my location", swap.
* Depart now / depart at (day + time), vehicle (car / two-wheeler / bus), weather (live or manual).
* Route cards: large ETA, "Arrive 6:04 PM", one context line ("Avoids the jam on Madhya Marg"),
  distance, a traffic strip showing congestion along the route. Cards: ReRouter (fastest),
  Shortest distance, Alternative.
* Traffic overlay on main roads (green / amber / red), click a road to see its predicted speed and to
  **report a jam or close the road** → instant reroute (the "dynamic" demo moment).
* Tabs on the chosen route: **Steps** (turn-by-turn with real road names), **When to leave**
  (ETA for every departure time, best slot highlighted), **Why this route** (the ML maths per road,
  Dijkstra vs A* nodes explored, with an animation of the search on the map).
* Shareable URL, keyboard shortcuts, works offline: if map tiles can't load, the road network
  itself is drawn as the base map.
* Visual language: calm, neutral map UI (no neon gradients), one accent colour, standard traffic colours.

### `ui/simple`
The current dashboard style (tabs: Route Planner, Speed Lab, Departure, Model Insights) with the
Route Planner on the real network: place dropdowns, conditions, shortest vs fastest, traffic layer.

## 5. Tests (pytest)
* Graph build from an OSM fixture: one-ways, roundabouts, parallel roads, loops, largest strongly connected part.
* Own Dijkstra = own A* = SciPy Dijkstra on the same graph (cost equal for many random pairs).
* Fastest route never takes longer than the shortest route; shortest is never longer in km.
* Closing a road on the fastest route moves the route off it.
* ML factor is monotonic (High traffic slower than Low, Fog slower than Clear).
* Traffic sampler reproduces P(traffic | hour) on arterials within tolerance.
* API smoke tests with Flask's test client; offline place search.
* When the real network file is present, the same checks run on it (`pytest -m realnet`).

## 6. Future improvements
Built in this round: real OSM network, live weather, alternatives, road closure / jam reporting,
departure-time optimiser on the real route, A* + search animation, turn-by-turn, offline mode, tests.

Next (documented, not built): live traffic adapter (TomTom / HERE flow API key), time-dependent
routing (traffic changes during a long trip), retraining the speed model on real probe data,
GNN / graph-based speed prediction, multi-modal (bus + walk), saved places, PWA install on phone.

## 7. Demo steps (filled in after the build): see `docs/DEMO.md`.
