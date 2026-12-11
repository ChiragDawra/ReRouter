# ReRouter viva demo guide

Branches:

| Branch | What it is | Open at |
|---|---|---|
| `feature/real-road-network` | Routing engine on real OpenStreetMap roads + `/api/v2` + tests | (no new page) |
| `ui/pro` | Polished map-first trip planner, for the viva | `http://127.0.0.1:8050/` |
| `ui/simple` | Plain form + map planner, for your friend | `http://127.0.0.1:8050/` |

Both UI branches keep the original CE-2 dashboard at `/dashboard`.

## One-time setup (needs internet)

```bash
git checkout feature/real-road-network
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python scripts/fetch_network.py                        # downloads Tricity roads once, tile by tile
git add data/network/tricity.json.gz && git commit -m "Add Tricity road network" && git push
```

If the download stops, run the same command again: finished tiles are kept in `data/osm/tiles/` and it resumes.
Each failed try prints what the server answered. `--tile 0.06` makes smaller, lighter requests. As a last resort,
export the roads yourself from overpass-turbo.eu as JSON and run
`python scripts/fetch_network.py --roads-json export.json`.

### Optional: live traffic comparison

The app can ask an outside router for the same trip and price its route on ReRouter's model:

- **OSRM** (OpenStreetMap's open-source router) works with no key. It has no traffic.
- **TomTom** adds live and typical traffic. It needs a free TomTom developer key that you create yourself
  (free tier: 2,500 routes a day). Before starting the server: `export TOMTOM_API_KEY=your-key`
  (Windows: `set TOMTOM_API_KEY=your-key`).

Without internet the comparison card just says it is unavailable; everything else works from the downloaded map.

The road file is small enough to commit, so every branch and your friend's copy work offline afterwards.
Check it with `pytest -q`: the `realnet` tests stop being skipped once the file is there.

## Before the viva

```bash
git checkout ui/pro && git merge feature/real-road-network   # only if the road file was pushed after the UI
python app/server.py
```

Open `http://127.0.0.1:8050/`. Map tiles and live weather need internet. Without internet the app draws the
roads itself from the downloaded file and you pick the weather by hand, so the demo still works.

## Five-minute demo script

1. **Real roads.** Point at the header: "Tricity, N km of real roads". Open **How this works** and say what is
   real (OpenStreetMap roads, one-ways, speed limits, places), learned (CE-2 regression and classifier) and
   simulated (today's traffic, drawn from P(traffic | hour) in the dataset).
2. **A trip.** Tap **Chitkara University** then **ISBT Sector 43** in the popular places. Read the banner:
   "ReRouter saves X min over the shortest route". Compare the route cards: minutes, arrival time, the coloured
   traffic strip and the congestion risk from the classifier.
3. **Conditions change the answer.** Set the time to **Wed 9:00 AM** (peak), then weather **Fog**, then the
   **Bus**. The route and minutes update each time. Press **Another day** to draw a different traffic day.
4. **Something happens on the road.** Click a red road on the chosen route, press **Close road**. ReRouter
   reroutes at once. Press **Report jam** on another road to show a softer penalty. **Clear reports** after.
5. **When to leave.** Open the **When to leave** tab: expected trip time for every hour, with the best hour in
   green and a button to plan for it.
6. **Why this route.** Open the **Why this route** tab: the ML speed factors for the weather, each road's
   free-flow and current speed, and Dijkstra vs A* (same answer, A* explores fewer junctions). Press
   **Show the search on the map** to animate both searches.
7. **Against a real map service.** Press **Compare with live maps** under the routes. The outside route is drawn
   dashed. Read the lines: what OSRM or TomTom expects, how long its route takes under ReRouter's simulated
   traffic, and how much of the road they share. With TomTom this compares against real traffic.
8. **Share.** Press the share button: the link reopens the same trip, time, weather and reports.

## Questions you may get

- **Is the traffic real?** ReRouter's own traffic is simulated. Roads are real, and the comparison card can
  show TomTom's live-traffic time for the same trip when a free key is set. Each
  road's traffic level is sampled from P(traffic | hour) learned from the 50,000 trips, adjusted by road type,
  and clustered in space so jams look realistic. The ML part is how much each level and weather slows a road.
- **How is a road's speed computed?** Free-flow speed (speed limit, else a typical speed for the road class)
  times the regression's predicted speed for (traffic, weather) divided by its prediction for (Low, Clear).
- **Why A\*?** Its heuristic (straight-line distance at the fastest speed on the map) never overestimates, so it
  returns the same optimal route as Dijkstra while exploring fewer junctions. SciPy's Dijkstra is used as a third
  check, and the tests compare all three.
- **What do the tests cover?** Graph building (one-ways, roundabouts, parallel roads), routing correctness against
  SciPy, the traffic model keeping the learned marginals, the API, and checks on the real network.

## Implemented in this round

- Real OpenStreetMap road graph (junctions, one-ways, roundabouts, speed limits, place search)
- ML speed factors on every road, simulated traffic by hour and day, live weather from Open-Meteo
- Fastest vs shortest vs alternative routes, turn-by-turn steps, arrival times
- Departure-time planner, incident reporting (jam, closure) with instant rerouting
- Dijkstra, A* and SciPy agreement, with a search animation for the viva
- Shareable trip links, offline road drawing when map tiles are unavailable, automated tests
- Comparison with OSRM or TomTom: their route on the map, map-matched onto our graph and timed on our model

## Future improvements

1. **Live traffic adapter:** plug in TomTom or HERE flow data where a key is available, falling back to the
   simulation; the speed formula stays the same.
2. **Time-dependent routing:** let traffic change while you drive on long trips (each road's speed taken at
   the time you reach it).
3. **Retrain on real probe data:** replace the synthetic dataset with GPS trips (for example Uber Movement-style
   speeds) so the model learns per-road speeds, not only per-level ones.
4. **Graph neural network speed prediction:** predict each road's speed from its neighbours' speeds.
5. **Multi-modal trips:** bus routes and walking from GTFS data, with transfers.
6. **Saved places and alerts:** home and college shortcuts, and a notification when the usual route slows down.
7. **Installable app:** a PWA with offline maps for a phone demo.
8. **Contraction hierarchies:** precomputed shortcuts for millisecond routing across a whole state.
