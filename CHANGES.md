# ARGUS: what changed and where (apply to your original repo)

Easiest: unzip `ARGUS-updated-full.zip` over your project (it excludes .venv, node_modules, .git), then delete the one file listed under DELETE. Or copy file by file using this table. "REPLACE" = overwrite your file with the new one. "NEW" = add the file.

## Backend: core logic
| File | Action | What changed |
|---|---|---|
| backend/app/simulation/engine.py | REPLACE | Deadlock handling: wait-for-graph cycle rotation, reroute, yield by rank, hard stop, static-route fallback, `congestion_stats()` |
| backend/app/path_planner/planner.py | REPLACE | `find_path(..., ignore_occupancy=)`, new `route_cost()`, `_is_open` helper |
| backend/app/planning/planner.py | REPLACE | Optional `path_planner` arg; distance + round-trip-aware agent selection |
| backend/app/scenario/runner.py | REPLACE | Passes `path_planner` into `PlanningEngine` (2-line change) |
| backend/app/api/routes.py | REPLACE | Per-session `with session.lock:` in handlers; passes planner to `PlanningEngine` |
| backend/app/api/session.py | REPLACE | `Session.lock`; `SessionStore` is now thread-safe and bounded (LRU eviction) |
| backend/app/api/main.py | REPLACE | CORS (`ARGUS_CORS_ORIGINS`) and `GET /health` |
| backend/app/geo/overpass.py | REPLACE | Retries with backoff, mirror fallback, TTL cache, `clear_cache()` |

## Backend: tests and benchmarks
| File | Action |
|---|---|
| backend/tests/simulation/test_congestion.py | NEW |
| backend/tests/path_planner/test_route_cost.py | NEW |
| backend/tests/planning/test_distance_aware.py | NEW |
| backend/tests/api/test_concurrency.py | NEW |
| backend/tests/api/test_health_and_cors.py | NEW |
| backend/tests/geo/conftest.py | NEW (stops retry tests from really sleeping) |
| backend/tests/geo/test_overpass_resilience.py | NEW |
| backend/tests/scenario/test_runner.py | REPLACE (the old "never settles" test asserted the deadlock bug; rewritten) |
| backend/benchmarks/congestion_benchmark.py | NEW |
| backend/benchmarks/assignment_benchmark.py | NEW |

## Packaging and docs
| File | Action |
|---|---|
| README.md | NEW |
| .github/workflows/ci.yml | NEW |
| backend/Dockerfile, backend/.dockerignore | NEW |
| backend/requirements.txt | NEW |
| backend/requirements-dev.txt, requirements.txt | REPLACE (unused SQLAlchemy/Redis/psycopg/websockets removed) |
| docs/simulation-model.md, docs/planning-model.md, docs/path-planner-api.md | REPLACE (new sections) |

## DELETE
- frontend/src/api/demoScenario.ts (entirely commented out, imported nowhere)

## Verify
```
cd backend && pip install -r requirements-dev.txt && python -m pytest -q   # 529 passed
python benchmarks/congestion_benchmark.py --runs 200 --platform DRONE
python benchmarks/assignment_benchmark.py --runs 200
```
