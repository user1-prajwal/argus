"""Tests for PlanningEngine's distance-aware agent selection (used when
a PathPlanner is supplied)."""

from __future__ import annotations

from typing import Callable

import pytest

from app.agent import Agent, AgentRegistry
from app.mission import Mission, MissionRegistry
from app.path_planner import PathPlanner
from app.planning import PlanningEngine
from app.world import Obstacle, World


@pytest.fixture
def world() -> World:
    return World(width=20, height=20)


@pytest.fixture
def agents() -> AgentRegistry:
    return AgentRegistry()


@pytest.fixture
def missions() -> MissionRegistry:
    return MissionRegistry()


@pytest.fixture
def smart_engine(world, agents, missions) -> PlanningEngine:
    return PlanningEngine(world, agents, missions, PathPlanner(world))


@pytest.fixture
def make_agent() -> Callable[..., Agent]:
    from app.agent import AgentActivity, HealthStatus, PlatformType

    def _make(agent_id: str, x: int, y: int, battery_level: int = 100) -> Agent:
        return Agent(
            id=agent_id, platform_type=PlatformType.DRONE, x=x, y=y,
            battery_level=battery_level, health_status=HealthStatus.ONLINE,
            activity=AgentActivity.IDLE, capabilities=frozenset(), current_mission_id=None,
        )

    return _make


@pytest.fixture
def make_mission() -> Callable[..., Mission]:
    from app.mission import MissionPriority, MissionStatus

    def _make(mission_id: str, target: tuple[int, int]) -> Mission:
        return Mission(
            id=mission_id, name=mission_id, description="d", priority=MissionPriority.MEDIUM,
            status=MissionStatus.PENDING, target_cells=frozenset({target}),
            required_capabilities=frozenset(), assigned_agent_ids=frozenset(),
        )

    return _make


def test_nearest_agent_is_chosen_over_a_higher_battery_far_one(
    smart_engine, agents, missions, make_agent, make_mission
) -> None:
    agents.add_agent(make_agent("far", 0, 0, battery_level=100))
    agents.add_agent(make_agent("near", 18, 18, battery_level=60))
    missions.add_mission(make_mission("m", (19, 19)))

    result = smart_engine.assign_mission("m")

    assert result["assigned_agent_id"] == "near"


def test_original_rule_still_applies_without_a_path_planner(
    world, agents, missions, make_agent, make_mission
) -> None:
    legacy = PlanningEngine(world, agents, missions)
    agents.add_agent(make_agent("far", 0, 0, battery_level=100))
    agents.add_agent(make_agent("near", 18, 18, battery_level=60))
    missions.add_mission(make_mission("m", (19, 19)))

    assert legacy.assign_mission("m")["assigned_agent_id"] == "far"


def test_nearer_agent_that_cannot_afford_the_round_trip_is_skipped(
    smart_engine, agents, missions, make_agent, make_mission
) -> None:
    # "near" is 8 moves away but has only 10 battery: a round trip needs 16.
    agents.add_agent(make_agent("near", 12, 19, battery_level=10))
    agents.add_agent(make_agent("farther", 5, 19, battery_level=100))
    missions.add_mission(make_mission("m", (19, 19)))

    assert smart_engine.assign_mission("m")["assigned_agent_id"] == "farther"


def test_distance_uses_real_routes_not_straight_lines(
    world, agents, missions, make_agent, make_mission
) -> None:
    # A wall makes the geometrically closer agent the longer real trip.
    for y in range(19):
        world.add_obstacle(Obstacle(id=f"w{y}", x=10, y=y, type="Wall"))
    engine = PlanningEngine(world, agents, missions, PathPlanner(world))
    agents.add_agent(make_agent("behind_wall", 9, 0))   # straight-line close
    agents.add_agent(make_agent("same_side", 13, 10))   # farther in a line, easier route
    missions.add_mission(make_mission("m", (11, 0)))

    assert engine.assign_mission("m")["assigned_agent_id"] == "same_side"


def test_equal_distance_prefers_higher_battery_then_lower_id(
    smart_engine, agents, missions, make_agent, make_mission
) -> None:
    agents.add_agent(make_agent("b", 5, 5, battery_level=80))
    agents.add_agent(make_agent("a", 5, 7, battery_level=80))   # same distance to (5,6)
    agents.add_agent(make_agent("c", 7, 6, battery_level=90))   # 2 away; "a"/"b" are 1 away
    missions.add_mission(make_mission("m", (5, 6)))

    # a and b are both 1 move away with equal battery -> lower id wins.
    assert smart_engine.assign_mission("m")["assigned_agent_id"] == "a"


def test_falls_back_to_the_original_rule_when_nobody_is_feasible(
    smart_engine, agents, missions, make_agent, make_mission
) -> None:
    agents.add_agent(make_agent("low", 0, 0, battery_level=5))
    agents.add_agent(make_agent("lower", 1, 0, battery_level=3))
    missions.add_mission(make_mission("m", (19, 19)))

    # Neither can reach and return; the mission is still assigned (the
    # SimulationEngine's own pre-flight check will fail it), exactly as
    # before this feature existed: highest battery wins.
    assert smart_engine.assign_mission("m")["assigned_agent_id"] == "low"


def test_selection_is_deterministic(smart_engine, agents, missions, make_agent, make_mission) -> None:
    for i, (x, y) in enumerate([(2, 2), (15, 3), (7, 18), (12, 12)]):
        agents.add_agent(make_agent(f"a{i}", x, y, battery_level=70 + i))
    missions.add_mission(make_mission("m", (10, 10)))
    first = smart_engine.assign_mission("m")["assigned_agent_id"]

    agents2, missions2 = AgentRegistry(), MissionRegistry()
    world2 = World(width=20, height=20)
    engine2 = PlanningEngine(world2, agents2, missions2, PathPlanner(world2))
    for i, (x, y) in enumerate([(2, 2), (15, 3), (7, 18), (12, 12)]):
        agents2.add_agent(make_agent(f"a{i}", x, y, battery_level=70 + i))
    missions2.add_mission(make_mission("m", (10, 10)))
    assert engine2.assign_mission("m")["assigned_agent_id"] == first


def test_rejects_a_non_path_planner(world, agents, missions) -> None:
    with pytest.raises(TypeError):
        PlanningEngine(world, agents, missions, path_planner="nope")  # type: ignore[arg-type]
