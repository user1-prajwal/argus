# ARGUS Fleet Operations Console — Frontend

React + TypeScript + Vite visualization frontend for the ARGUS API
(`backend/app/api`). This is a pure visualization layer: it creates a
scenario, displays what the backend reports, and calls the simulation
control endpoints. It computes nothing about assignment, routing,
battery, mission state, or where obstacles are — every value shown
comes directly from an API response.

There is **no fixed or fake demo scenario**. Every session is built
from a real geographic area the user selects inside Bengaluru, and its
obstacles come from real OpenStreetMap building footprints
(`backend/app/geo`) — not a hardcoded wall or grid layout.

## Setup

```bash
cd frontend
npm install
```

## Run

Start the ARGUS API first (from `backend/`):

```bash
uvicorn app.api.main:app --reload
```

Then, in `frontend/`:

```bash
npm run dev
```

Open the printed local URL (default `http://localhost:5173`). The dev
server proxies `/api/*` to `http://localhost:8000` — see
`vite.config.ts`.

## Build

```bash
npm run build      # tsc -b && vite build
npm run typecheck   # tsc --noEmit only
```

Output goes to `dist/`.

## What it does

1. On load, the map centers on a fixed Bengaluru reference point
   (`BENGALURU_CENTER` in `src/geo/coordinates.ts` — used only to aim
   the initial view, never sent to the backend or used as a
   scenario's actual bounds). No session exists yet.
2. The user clicks two opposite corners on the map
   (`OperatingAreaSelector.tsx` + `GeoMap.tsx`'s `"select-area"` mode)
   to define a small operating rectangle.
3. Confirming calls `POST /scenarios/geo` with that bounding box
   (`useScenario.ts`'s `createFromArea`). The backend queries Overpass
   for real building footprints inside it, rasterizes them into World
   obstacles, and returns a session — see
   `backend/app/geo/scenario_builder.py`.
4. From there the console behaves like any operations console: state
   polls via `GET /scenarios/{id}` and `GET /scenarios/{id}/metrics`,
   Start/Step/Run call the matching endpoints and re-fetch state
   afterward. The frontend never advances tick state itself.

## Geographic mapping

`src/geo/coordinates.ts` mirrors `backend/app/geo/conversion.py`'s
math exactly — same field names (`south`/`west`/`north`/`east`), same
center-anchored reversibility reasoning. Unlike earlier versions of
this module, there is **no fixed `MAP_BOUNDS` constant** — every
function takes `bounds`/`worldWidth`/`worldHeight` as explicit
parameters, sourced from whatever the backend actually built and
echoed back (`GeoScenarioCreateResponse.bounds` at creation,
`ScenarioStateResponse.geo_bounds` on every subsequent state fetch).
Reversibility (`worldToGeo` then `geoToWorld` recovers the same cell)
was verified by round-tripping all cells computationally, not just
asserted in a comment.

The backend's own coordinate model (World, PathPlanner,
SimulationEngine) is untouched — geography is a presentation-layer
concern only. Every API call still sends/receives plain World `(x,
y)`; `GeoMap.tsx` is the one place conversion happens, at the
component's boundary (state → markers, and map click → mission
`target_cells` or operating-area corners).

## Building obstacles on the map

Obstacle cells are **not** drawn as a separate layer on this map. They
already exist inside the World the backend generated from real
building data — the frontend has no independent obstacle-geometry feed
to draw from (the state endpoint reports only a World-level obstacle
*count*, matching the rest of this project's "no field is invented
that the backend does not already expose" rule). What the map does
show — agent positions, mission targets, and real backend routes — all
implicitly respect those obstacles, because `PathPlanner` already
routed around them before the frontend ever sees a route.

## Route rendering

The map draws each agent's real route, fetched from
`GET /scenarios/{session_id}/agents/{agent_id}/route` —
`SimulationEngine`'s actual current route for that agent, not a
client-side approximation. The route is split visually at the agent's
current cell — the traveled segment renders as a solid,
activity-colored trail, the remaining segment as a dashed line. An
agent that is idle, unassigned, or has just arrived simply has no
entry in the route map and draws no line.

## Mission creation via map click

Clicking the map while a scenario exists and is `not_started` stages a
candidate mission target (`MissionDraftPanel.tsx`). There is still no
endpoint to add a mission to an already-created session, so submitting
a draft mission (`useScenario.ts`'s `addMissionAndRecreate`)
regenerates the scenario from the **same operating area** (same
bounds, same world size) with the new mission included —
deterministic, since the same bounds queried against the same OSM data
produce an equivalent World (`backend/app/geo/conversion.py`). This
resets any tick progress; that tradeoff is stated in the draft panel's
own copy.

## Known limitations

- **Area size guard**: the backend rejects an operating area larger
  than ~9 sq km (`backend/app/geo/scenario_builder.py`,
  `_MAX_AREA_SQ_KM`) as a 422 — Overpass is a shared public resource,
  not a bulk-download target. A too-large selection surfaces through
  the existing error banner.
- **OSM data freshness**: Overpass returns whatever OSM currently
  holds; re-selecting the exact same area later could return different
  building data if the map has been edited since.
- **Multipolygon buildings**: only a relation's first "outer" ring is
  used (see `backend/app/geo/overpass.py`) — holes/courtyards and
  multiple disjoint outer rings on one relation are not fully modeled.
- **Building footprints only**: no other OSM feature type (trees,
  water, power lines, no-fly zones) is modeled as an obstacle.

## Project layout

```
src/
  api/          Thin fetch client (client.ts)
  components/   Presentational React components, one concern each
                (GeoMap.tsx is the primary map, and now also drives
                operating-area selection before a session exists;
                WorldMap.tsx, the earlier SVG grid, remains in the
                tree but is unused by App.tsx)
  geo/          World <-> geographic coordinate mapping (parameterized,
                no fixed bounds), platform icon glyphs
  hooks/        useScenario (session lifecycle, area-based creation)
                + useSelection (UI-only)
  types/        TypeScript types mirroring backend/app/api/schemas.py
  styles/       Design tokens (tokens.css) + global base styles
```
