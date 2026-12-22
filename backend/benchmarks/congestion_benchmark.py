"""Seeded benchmark: how often does a congested multi-agent run settle?

Builds N reproducible scenarios -- a 24x16 map split by three walls with
narrow doors, scattered obstacles, 8 agents and 8 missions -- and runs
each to completion (or MAX_TICKS). Reports the share of runs that settle,
mission outcomes, and ticks to settle.

Run from backend/:

    python benchmarks/congestion_benchmark.py --runs 200 --platform DRONE
    python benchmarks/congestion_benchmark.py --runs 200 --platform GROUND_ROBOT

It only uses APIs that exist in both the original and the current code, so
the same file can be pointed at an older checkout to compare before/after.
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agent import (  # noqa: E402
    Agent,
    AgentActivity,
    AgentRegistry,
    HealthStatus,
    PlatformType,
)
from app.mission import (  # noqa: E402
    Mission,
    MissionPriority,
    MissionRegistry,
    MissionStatus,
)
from app.path_planner import PathPlanner  # noqa: E402
from app.planning import PlanningEngine  # noqa: E402
from app.simulation import SimulationEngine  # noqa: E402
from app.world import Obstacle, World  # noqa: E402

WIDTH, HEIGHT = 24, 16
N_AGENTS, N_MISSIONS = 8, 8
MAX_TICKS = 600


def build(seed: int, platform: PlatformType):
    rng = random.Random(seed)
    world = World(WIDTH, HEIGHT)
    blocked: set[tuple[int, int]] = set()
    for wall_x in (6, 12, 18):
        doors = set(rng.sample(range(HEIGHT), rng.choice((1, 2))))
        for y in range(HEIGHT):
            if y not in doors:
                blocked.add((wall_x, y))
    for _ in range(int(WIDTH * HEIGHT * 0.04)):
        blocked.add((rng.randrange(WIDTH), rng.randrange(HEIGHT)))
    for i, (x, y) in enumerate(sorted(blocked)):
        world.add_obstacle(Obstacle(id=f"o{i}", x=x, y=y, type="Wall"))

    free = [(x, y) for x in range(WIDTH) for y in range(HEIGHT) if (x, y) not in blocked]
    rng.shuffle(free)
    agents = AgentRegistry()
    for i in range(N_AGENTS):
        x, y = free.pop()
        agents.add_agent(
            Agent(
                id=f"a{i}", platform_type=platform, x=x, y=y, battery_level=100,
                health_status=HealthStatus.ONLINE, activity=AgentActivity.IDLE,
                capabilities=frozenset(), current_mission_id=None,
            )
        )
    missions = MissionRegistry()
    priorities = list(MissionPriority)
    for i in range(N_MISSIONS):
        missions.add_mission(
            Mission(
                id=f"m{i}", name=f"m{i}", description="bench",
                priority=rng.choice(priorities), status=MissionStatus.PENDING,
                target_cells=frozenset({free.pop()}),
                required_capabilities=frozenset(), assigned_agent_ids=frozenset(),
            )
        )
    path_planner = PathPlanner(world)
    return (
        world, agents, missions,
        PlanningEngine(world, agents, missions),
        SimulationEngine(world, agents, missions, path_planner),
    )


def settled(engine: SimulationEngine, missions: MissionRegistry) -> bool:
    s = engine.simulation_summary()
    if s["agents_executing"] or s["agents_returning"]:
        return False
    return not any(m.status is MissionStatus.ASSIGNED for m in missions.list_missions())


def run_one(seed: int, platform: PlatformType) -> dict:
    world, agents, missions, planning, engine = build(seed, platform)
    planning.plan()
    ticks = 0
    while ticks < MAX_TICKS and not settled(engine, missions):
        engine.step()
        ticks += 1
    summary = engine.simulation_summary()
    return {
        "settled": settled(engine, missions),
        "ticks": ticks,
        "completed": summary["missions_completed"],
        "failed": summary["missions_failed"],
        "stuck_in_progress": summary["missions_in_progress"],
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=200)
    parser.add_argument("--platform", default="DRONE", choices=[p.value for p in PlatformType])
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    platform = PlatformType(args.platform)
    results = [run_one(seed, platform) for seed in range(args.runs)]
    settled_runs = [r for r in results if r["settled"]]
    summary = {
        "runs": args.runs,
        "platform": args.platform,
        "settled_pct": round(100 * len(settled_runs) / args.runs, 1),
        "completed_per_run": round(statistics.mean(r["completed"] for r in results), 2),
        "failed_per_run": round(statistics.mean(r["failed"] for r in results), 2),
        "stuck_in_progress_per_run": round(
            statistics.mean(r["stuck_in_progress"] for r in results), 2
        ),
        "median_ticks_when_settled": (
            statistics.median(r["ticks"] for r in settled_runs) if settled_runs else None
        ),
    }
    print(json.dumps(summary) if args.json else json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
