# ARGUS — Multi-Agent Fleet Simulator

A simulator for coordinating a fleet of autonomous agents (drones, ground robots) over a grid world, with a FastAPI backend and a React + TypeScript + Leaflet operations console. Operating areas can be generated from **real OpenStreetMap building footprints**.

Solo project: design, backend, frontend, tests and docs are my own work.

## What it does

- **Mission planning** — assigns missions to agents by priority, required capabilities, battery, and *real route distance*.
- **Routing** — A* on an 8-direction grid with an octile heuristic, corner-cut prevention and deterministic tie-breaking.
- **Execution engine** — tick-based simulation: movement, battery accounting, round-trip safety checks, multi-waypoint area coverage, return-to-launch.
- **Congestion handling** — detects deadlocks with a wait-for graph and recovers in layers (cycle rotation → reroute → priority-based yield → hard stop).
- **Geo scenarios** — fetches building footprints from the Overpass API and rasterizes them into obstacle grids (point-in-polygon + segment-intersection geometry).
- **API** — session-based REST API, thread-safe, bounded in-memory store, health check, configurable CORS.

## Architecture

```
React/TS console ──HTTP──▶ FastAPI routes ──▶ Session (lock)
                                                 │
        ┌───────────────┬────────────────┬───────┴────────┐
   PlanningEngine   PathPlanner    SimulationEngine    Geo layer
   (who does what)  (A*, costs)    (ticks, congestion) (Overpass → grid)
        └───────────────┴──── World · AgentRegistry · MissionRegistry ────┘
```

Design docs for every module are in [`docs/`](docs/).

## Run it

```bash
# backend
cd backend && pip install -r requirements-dev.txt
python -m pytest -q                       # full test suite
uvicorn app.api.main:app --reload         # http://localhost:8000/docs

# frontend
cd frontend && npm install && npm run dev # http://localhost:5173

# or the backend in Docker
docker build -t argus-api backend && docker run -p 8000:8000 argus-api
```

Deployment: set `ARGUS_CORS_ORIGINS` on the API to the frontend's origin and `VITE_API_BASE_URL` on the frontend to the API's origin.

## Measured results

Reproduce with the scripts in [`backend/benchmarks/`](backend/benchmarks/). All use seeded scenarios, so they are repeatable.

**Deadlock recovery** — 200 seeded scenarios: 24×16 map split by three walls with 1–2 cell doors, 8 agents, 8 missions.

| | Original engine | Current |
|---|---|---|
| Runs that settle (drones) | 21.5% | 100% |
| Runs that settle (ground robots) | 21.5% | 100% |
| Missions completed per run (drones) | 4.04 | 7.04 |
| Missions completed per run (ground robots) | 4.04 | 5.71 |

The 157 unsettled original runs were all fully frozen (no agent moved for 50 further ticks), i.e. true deadlocks. Drones may swap cells head-on (modeling assumption: altitude separation); ground robots may not, so a corridor encounter costs them one mission (2.29 failed/run vs 0.96 for drones).

**Distance-aware assignment** — 200 seeded scenarios, 30×30 map, 8 drones, 5 missions, same engine, only the selection rule differs. Baseline is the original rule (highest battery first, distance ignored).

| | Battery-based | Distance-aware |
|---|---|---|
| Mean mission completion (ticks) | 14.5 | 6.9 |
| Mean total moves | 144.0 | 69.0 |

**Concurrency** — before per-session locking, 40 concurrent `/step` calls on one session produced HTTP 500s and duplicated tick numbers (all 15 trials failed, 13 of 600 requests 500'd); now 0 of 600.

## Limitations

- Sessions are in memory and single-process: no persistence, run one worker.
- Congestion handling is reactive, not optimal; a time-aware planner (cooperative A* / reservation table) would avoid many conflicts up front.
- Assignment is greedy per mission, not a globally optimal matching.
- Charging stations exist in the world model but agents do not yet recharge.
- Benchmarks are synthetic; they show relative effect, not real-world performance.
