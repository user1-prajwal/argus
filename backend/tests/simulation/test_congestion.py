"""Tests for SimulationEngine's congestion handling: cycle resolution,
reroute, yield, and the hard stop. See the "Congestion handling"
comment block at the top of app/simulation/engine.py.
"""

from __future__ import annotations

from typing import Callable

from app.agent import (
    Agent,
    AgentActivity,
    AgentRegistry,
    PlatformType,
)
from app.mission import Mission, MissionPriority, MissionRegistry, MissionStatus
from app.path_planner import Route
from app.simulation import SimulationEngine
from app.simulation.engine import _HARD_STOP_AFTER, _YIELD_AFTER, _Execution
from app.world import Obstacle, World


def _run_until_settled(engine: SimulationEngine, limit: int = 300) -> int:
    """Step until no agent is executing or returning; return ticks run."""
    for tick in range(limit):
        summary = engine.simulation_summary()
        if summary["agents_executing"] + summary["agents_returning"] == 0 and tick > 0:
            return tick
        engine.step()
    return limit


def _corridor(world_width: int = 10) -> World:
    return World(width=world_width, height=1)


# ----------------------------------------------------------------------
# 1. Cycle resolution
# ----------------------------------------------------------------------


def test_head_on_drones_swap_and_both_missions_complete(
    agents: AgentRegistry,
    missions: MissionRegistry,
    make_agent: Callable[..., Agent],
    make_mission: Callable[..., Mission],
    assign: Callable[[Agent, Mission], None],
) -> None:
    world = _corridor()
    from app.path_planner import PathPlanner

    engine = SimulationEngine(world, agents, missions, PathPlanner(world))
    assign(make_agent(agent_id="a1", x=0, y=0), make_mission("m1", target_cells=frozenset({(8, 0)})))
    assign(make_agent(agent_id="a2", x=9, y=0), make_mission("m2", target_cells=frozenset({(1, 0)})))

    _run_until_settled(engine)

    assert missions.get_mission("m1").status is MissionStatus.COMPLETED
    assert missions.get_mission("m2").status is MissionStatus.COMPLETED
    assert engine.congestion_stats()["cycles_resolved"] >= 1
    assert engine.congestion_stats()["hard_stops"] == 0
    assert (agents.get_agent("a1").x, agents.get_agent("a2").x) == (0, 9)
    assert agents.get_agent("a1").activity is AgentActivity.IDLE


def test_rotation_of_four_ground_robots_resolves_for_non_drones(
    world: World,
    agents: AgentRegistry,
    missions: MissionRegistry,
    path_planner,
    make_agent: Callable[..., Agent],
) -> None:
    # Four agents on a 2x2 block, each wanting the next one's cell
    # clockwise. Nothing can move by waiting, but a pure rotation
    # crosses no edge, so it is allowed for every platform type.
    ring = [(0, 0), (1, 0), (1, 1), (0, 1)]
    for index, (x, y) in enumerate(ring):
        agents.add_agent(
            make_agent(
                agent_id=f"r{index}",
                platform_type=PlatformType.GROUND_ROBOT,
                x=x,
                y=y,
                activity=AgentActivity.RETURNING,
            )
        )
    engine = SimulationEngine(world, agents, missions, path_planner)
    for index, (x, y) in enumerate(ring):
        following = ring[(index + 1) % 4]
        far_away = (5 + index, 5)
        engine._executions[f"r{index}"] = _Execution(
            mission_id=None,
            route=Route(cells=((x, y), following, far_away), length=2),
            progress=0,
            launch_position=(x, y),
        )
    occupied_before = {c for c in ring if world._is_occupied(*c)}

    result = engine.step()

    assert sorted(result["moved"]) == ["r0", "r1", "r2", "r3"]
    assert result["waiting"] == []
    for index in range(4):
        agent = agents.get_agent(f"r{index}")
        assert (agent.x, agent.y) == ring[(index + 1) % 4]
    assert {c for c in ring if world._is_occupied(*c)} == occupied_before
    assert engine.congestion_stats()["cycles_resolved"] == 1


def test_two_ground_robots_do_not_swap_edges(
    agents: AgentRegistry,
    missions: MissionRegistry,
    make_agent: Callable[..., Agent],
    make_mission: Callable[..., Mission],
    assign: Callable[[Agent, Mission], None],
) -> None:
    from app.path_planner import PathPlanner

    world = _corridor()
    engine = SimulationEngine(world, agents, missions, PathPlanner(world))
    robot = PlatformType.GROUND_ROBOT
    assign(
        make_agent(agent_id="a1", platform_type=robot, x=0, y=0),
        make_mission("m1", target_cells=frozenset({(8, 0)})),
    )
    assign(
        make_agent(agent_id="a2", platform_type=robot, x=9, y=0),
        make_mission("m2", target_cells=frozenset({(1, 0)})),
    )

    _run_until_settled(engine)

    assert engine.congestion_stats()["cycles_resolved"] == 0
    # Two physical robots can never pass each other in a 1-wide corridor.
    # Exactly one gives way (the lower-ranked), so the other completes.
    statuses = {m.id: m.status for m in missions.list_missions()}
    assert sorted(statuses.values(), key=lambda s: s.value) == sorted(
        [MissionStatus.COMPLETED, MissionStatus.FAILED], key=lambda s: s.value
    )


# ----------------------------------------------------------------------
# 3. Yield: the lower-ranked party gives way
# ----------------------------------------------------------------------


def _head_on_robots(
    agents, missions, make_agent, make_mission, assign, p1: MissionPriority, p2: MissionPriority
) -> SimulationEngine:
    from app.path_planner import PathPlanner

    world = _corridor()
    engine = SimulationEngine(world, agents, missions, PathPlanner(world))
    robot = PlatformType.GROUND_ROBOT
    assign(
        make_agent(agent_id="a1", platform_type=robot, x=0, y=0),
        make_mission("m1", priority=p1, target_cells=frozenset({(8, 0)})),
    )
    assign(
        make_agent(agent_id="a2", platform_type=robot, x=9, y=0),
        make_mission("m2", priority=p2, target_cells=frozenset({(1, 0)})),
    )
    return engine


def test_equal_priority_head_on_the_higher_agent_id_yields(
    agents, missions, make_agent, make_mission, assign
) -> None:
    engine = _head_on_robots(
        agents, missions, make_agent, make_mission, assign,
        MissionPriority.MEDIUM, MissionPriority.MEDIUM,
    )
    _run_until_settled(engine)
    assert missions.get_mission("m1").status is MissionStatus.COMPLETED
    assert missions.get_mission("m2").status is MissionStatus.FAILED
    assert engine.congestion_stats()["yields"] == 1


def test_higher_mission_priority_wins_regardless_of_agent_id(
    agents, missions, make_agent, make_mission, assign
) -> None:
    engine = _head_on_robots(
        agents, missions, make_agent, make_mission, assign,
        MissionPriority.LOW, MissionPriority.CRITICAL,
    )
    _run_until_settled(engine)
    assert missions.get_mission("m2").status is MissionStatus.COMPLETED
    assert missions.get_mission("m1").status is MissionStatus.FAILED


def test_head_on_robots_end_back_home_and_idle(
    agents, missions, make_agent, make_mission, assign
) -> None:
    engine = _head_on_robots(
        agents, missions, make_agent, make_mission, assign,
        MissionPriority.MEDIUM, MissionPriority.MEDIUM,
    )
    _run_until_settled(engine)
    a1, a2 = agents.get_agent("a1"), agents.get_agent("a2")
    assert (a1.x, a2.x) == (0, 9)
    assert a1.activity is AgentActivity.IDLE and a2.activity is AgentActivity.IDLE


def test_congestion_resolution_is_deterministic(
    agents, missions, make_agent, make_mission, assign
) -> None:
    def run_once() -> list[dict]:
        a, m = AgentRegistry(), MissionRegistry()
        from app.path_planner import PathPlanner

        world = _corridor()
        engine = SimulationEngine(world, a, m, PathPlanner(world))
        robot = PlatformType.GROUND_ROBOT
        for agent_id, x, mission_id, target in (("a1", 0, "m1", 8), ("a2", 9, "m2", 1)):
            a.add_agent(make_agent(agent_id=agent_id, platform_type=robot, x=x, y=0))
            m.add_mission(make_mission(mission_id, target_cells=frozenset({(target, 0)})))
            m.assign_agents(mission_id, {agent_id})
            m.update_status(mission_id, MissionStatus.ASSIGNED)
            a.assign_mission(agent_id, mission_id)
            a.update_activity(agent_id, AgentActivity.ASSIGNED)
        return [engine.step() for _ in range(80)]

    assert run_once() == run_once()


# ----------------------------------------------------------------------
# 2. Reroute
# ----------------------------------------------------------------------


def test_blocked_agent_reroutes_around_a_persistent_blocker(
    agents: AgentRegistry,
    missions: MissionRegistry,
    make_agent: Callable[..., Agent],
    make_mission: Callable[..., Mission],
    assign: Callable[[Agent, Mission], None],
) -> None:
    from app.path_planner import PathPlanner

    world = World(width=5, height=3)
    engine = SimulationEngine(world, agents, missions, PathPlanner(world))
    assign(
        make_agent(agent_id="a1", x=0, y=1, battery_level=100),
        make_mission("m1", target_cells=frozenset({(4, 1)})),
    )
    engine.step()  # pickup
    world._occupy_cell(1, 1)  # something stands right in the way, and stays

    for _ in range(30):
        engine.step()

    assert missions.get_mission("m1").status is MissionStatus.COMPLETED
    assert engine.congestion_stats()["reroutes"] >= 1
    assert engine.congestion_stats()["yields"] == 0


def test_reroute_is_refused_when_the_detour_is_not_affordable(
    agents: AgentRegistry,
    missions: MissionRegistry,
    make_agent: Callable[..., Agent],
    make_mission: Callable[..., Mission],
    assign: Callable[[Agent, Mission], None],
) -> None:
    from app.path_planner import PathPlanner

    # Straight line costs 4 out + 4 back = 8 battery, and the agent has
    # exactly 8. Any detour would cost more than it has, so rerouting
    # must be refused (battery can never be allowed to go negative).
    world = World(width=5, height=3)
    engine = SimulationEngine(world, agents, missions, PathPlanner(world))
    assign(
        make_agent(agent_id="a1", x=0, y=1, battery_level=8),
        make_mission("m1", target_cells=frozenset({(4, 1)})),
    )
    engine.step()  # pickup
    world._occupy_cell(1, 1)

    for _ in range(_YIELD_AFTER + 2):
        engine.step()

    assert engine.congestion_stats()["reroutes"] == 0
    assert agents.get_agent("a1").battery_level == 8  # never moved, never spent
    # With nothing movable on the other side, it gives up cleanly.
    assert missions.get_mission("m1").status is MissionStatus.FAILED
    assert agents.get_agent("a1").activity is AgentActivity.IDLE


# ----------------------------------------------------------------------
# 4. Hard stop: a run can never hang forever
# ----------------------------------------------------------------------


def test_walled_in_returning_agent_is_eventually_parked_not_hung(
    agents: AgentRegistry,
    missions: MissionRegistry,
    make_agent: Callable[..., Agent],
) -> None:
    from app.path_planner import PathPlanner

    world = World(width=7, height=7)
    # Box the agent in completely with obstacles so no route home exists.
    for index, (x, y) in enumerate(
        [(x, y) for x in (2, 3, 4) for y in (2, 3, 4) if (x, y) != (3, 3)]
    ):
        world.add_obstacle(Obstacle(id=f"w{index}", x=x, y=y, type="Wall"))
    agents.add_agent(
        make_agent(agent_id="a1", x=3, y=3, activity=AgentActivity.RETURNING)
    )
    engine = SimulationEngine(world, agents, missions, PathPlanner(world))
    engine._executions["a1"] = _Execution(
        mission_id=None, route=None, progress=0, launch_position=(0, 0)
    )

    for _ in range(_HARD_STOP_AFTER + 1):
        engine.step()

    assert "a1" not in engine._executions
    assert agents.get_agent("a1").activity is AgentActivity.IDLE
    assert engine.congestion_stats()["hard_stops"] == 1
    assert engine.simulation_summary()["agents_returning"] == 0
