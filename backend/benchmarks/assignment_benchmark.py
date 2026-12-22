"""Seeded benchmark: battery-based vs distance-aware agent assignment.

Both strategies run the SAME seeded scenarios on the SAME engine; the only
difference is whether PlanningEngine is given a PathPlanner.

    python benchmarks/assignment_benchmark.py --runs 200

Scenario: 30x30 map with 4% scattered obstacles, 8 drones with random
battery (50-100) at random cells, 5 single-target missions. More agents than
missions, so WHICH agent is chosen matters.
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agent import Agent, AgentActivity, AgentRegistry, HealthStatus, PlatformType  # noqa: E402
from app.mission import Mission, MissionPriority, MissionRegistry, MissionStatus  # noqa: E402
from app.path_planner import PathPlanner  # noqa: E402
from app.planning import PlanningEngine  # noqa: E402
from app.simulation import SimulationEngine  # noqa: E402
from app.world import Obstacle, World  # noqa: E402

SIZE, N_AGENTS, N_MISSIONS, MAX_TICKS = 30, 8, 5, 400


def build(seed: int, distance_aware: bool):
    rng = random.Random(seed)
    world = World(SIZE, SIZE)
    blocked = {(rng.randrange(SIZE), rng.randrange(SIZE)) for _ in range(int(SIZE * SIZE * 0.04))}
    for i, (x, y) in enumerate(sorted(blocked)):
        world.add_obstacle(Obstacle(id=f"o{i}", x=x, y=y, type="Wall"))
    free = [(x, y) for x in range(SIZE) for y in range(SIZE) if (x, y) not in blocked]
    rng.shuffle(free)
    agents = AgentRegistry()
    for i in range(N_AGENTS):
        x, y = free.pop()
        agents.add_agent(Agent(
            id=f"a{i}", platform_type=PlatformType.DRONE, x=x, y=y,
            battery_level=rng.randint(50, 100), health_status=HealthStatus.ONLINE,
            activity=AgentActivity.IDLE, capabilities=frozenset(), current_mission_id=None,
        ))
    missions = MissionRegistry()
    for i in range(N_MISSIONS):
        missions.add_mission(Mission(
            id=f"m{i}", name=f"m{i}", description="bench", priority=MissionPriority.MEDIUM,
            status=MissionStatus.PENDING, target_cells=frozenset({free.pop()}),
            required_capabilities=frozenset(), assigned_agent_ids=frozenset(),
        ))
    planner = PathPlanner(world)
    planning = PlanningEngine(world, agents, missions, planner if distance_aware else None)
    return planning, SimulationEngine(world, agents, missions, planner), missions


def run_one(seed: int, distance_aware: bool) -> dict:
    planning, engine, missions = build(seed, distance_aware)
    planning.plan()
    moves, completion_tick, ticks = 0, {}, 0
    while ticks < MAX_TICKS:
        summary = engine.simulation_summary()
        if (summary["agents_executing"] + summary["agents_returning"] == 0
                and not any(m.status is MissionStatus.ASSIGNED for m in missions.list_missions())):
            break
        result = engine.step()
        moves += len(result["moved"])
        for mission_id in result["completed_missions"]:
            completion_tick[mission_id] = ticks
        ticks += 1
    s = engine.simulation_summary()
    return {
        "moves": moves, "ticks": ticks, "completed": s["missions_completed"],
        "failed": s["missions_failed"],
        "mean_completion": statistics.mean(completion_tick.values()) if completion_tick else None,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=200)
    args = parser.parse_args()
    out = {}
    for label, flag in (("battery_based", False), ("distance_aware", True)):
        rs = [run_one(seed, flag) for seed in range(args.runs)]
        out[label] = {
            "completed_per_run": round(statistics.mean(r["completed"] for r in rs), 2),
            "failed_per_run": round(statistics.mean(r["failed"] for r in rs), 2),
            "mean_mission_completion_tick": round(
                statistics.mean(r["mean_completion"] for r in rs if r["mean_completion"] is not None), 1),
            "mean_ticks_to_settle": round(statistics.mean(r["ticks"] for r in rs), 1),
            "mean_total_moves": round(statistics.mean(r["moves"] for r in rs), 1),
        }
    b, d = out["battery_based"], out["distance_aware"]
    out["improvement_pct"] = {
        "mean_mission_completion_tick": round(100 * (1 - d["mean_mission_completion_tick"] / b["mean_mission_completion_tick"]), 1),
        "mean_total_moves": round(100 * (1 - d["mean_total_moves"] / b["mean_total_moves"]), 1),
    }
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
