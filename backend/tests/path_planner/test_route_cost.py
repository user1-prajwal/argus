"""Tests for PathPlanner.route_cost and find_path(ignore_occupancy=True)."""

from __future__ import annotations

import pytest

from app.path_planner import PathPlanner
from app.world import Obstacle, World


@pytest.fixture
def world() -> World:
    return World(width=10, height=10)


@pytest.fixture
def planner(world: World) -> PathPlanner:
    return PathPlanner(world)


def test_route_cost_matches_find_path_length_on_an_open_grid(planner: PathPlanner) -> None:
    route = planner.find_path(0, 0, 6, 3)
    assert route is not None
    assert planner.route_cost(0, 0, 6, 3) == route.length


def test_route_cost_works_when_the_start_cell_is_occupied(
    world: World, planner: PathPlanner
) -> None:
    # An agent standing on its start cell marks it occupied. find_path
    # refuses such a start; route_cost is the "cost of leaving here".
    world._occupy_cell(0, 0)
    assert planner.find_path(0, 0, 4, 0) is None
    assert planner.route_cost(0, 0, 4, 0) == 4


def test_route_cost_is_zero_for_start_equal_goal(planner: PathPlanner) -> None:
    assert planner.route_cost(3, 3, 3, 3) == 0


def test_route_cost_is_none_when_goal_is_an_obstacle(world: World, planner: PathPlanner) -> None:
    world.add_obstacle(Obstacle(id="o", x=5, y=5, type="Wall"))
    assert planner.route_cost(0, 0, 5, 5) is None


def test_route_cost_is_none_when_goal_is_walled_off(world: World, planner: PathPlanner) -> None:
    for x in range(10):
        world.add_obstacle(Obstacle(id=f"w{x}", x=x, y=5, type="Wall"))
    assert planner.route_cost(0, 0, 0, 9) is None


def test_route_cost_routes_around_obstacles(world: World, planner: PathPlanner) -> None:
    for y in range(9):
        world.add_obstacle(Obstacle(id=f"w{y}", x=5, y=y, type="Wall"))
    straight = 9
    assert planner.route_cost(0, 0, 9, 0) > straight


def test_route_cost_still_treats_other_agents_as_blocking(
    world: World, planner: PathPlanner
) -> None:
    world._occupy_cell(5, 0)
    # A bystander on the shortest line forces a detour of at least one move.
    assert planner.route_cost(0, 0, 9, 0) >= 9
    world._occupy_cell(9, 0)
    assert planner.route_cost(0, 0, 9, 0) is None  # goal itself is taken


def test_route_cost_validates_coordinates(planner: PathPlanner) -> None:
    with pytest.raises(ValueError):
        planner.route_cost(0, 0, 99, 0)
    with pytest.raises(TypeError):
        planner.route_cost(0, "x", 1, 1)  # type: ignore[arg-type]


def test_ignore_occupancy_finds_a_route_through_a_parked_agent(
    world: World, planner: PathPlanner
) -> None:
    # 1-wide corridor fully blocked by an agent: no normal route exists,
    # but the static (obstacle-only) route does.
    corridor = World(width=8, height=1)
    corridor_planner = PathPlanner(corridor)
    corridor._occupy_cell(4, 0)
    assert corridor_planner.find_path(0, 0, 7, 0) is None
    static = corridor_planner.find_path(0, 0, 7, 0, ignore_occupancy=True)
    assert static is not None and static.length == 7


def test_ignore_occupancy_still_respects_obstacles(world: World, planner: PathPlanner) -> None:
    for x in range(10):
        world.add_obstacle(Obstacle(id=f"w{x}", x=x, y=5, type="Wall"))
    assert planner.find_path(0, 0, 0, 9, ignore_occupancy=True) is None


def test_default_behavior_is_unchanged_when_not_ignoring_occupancy(
    world: World, planner: PathPlanner
) -> None:
    world._occupy_cell(0, 0)
    assert planner.find_path(0, 0, 3, 0) is None
