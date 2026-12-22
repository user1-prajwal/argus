"""The SimulationEngine class: advances a running multi-agent simulation."""

from __future__ import annotations

from dataclasses import dataclass, replace

from app.agent import (
    Agent,
    AgentActivity,
    AgentNotFoundError,
    AgentRegistry,
    HealthStatus,
    PlatformType,
)
from app.mission import Mission, MissionPriority, MissionRegistry, MissionStatus
from app.path_planner import PathPlanner, Route
from app.world import World

_MOVE_COST = 1

# ----------------------------------------------------------------------
# Congestion handling (deadlock detection and recovery)
#
# Agents block each other because an occupied cell is not walkable. The
# original engine simply waited, which hangs forever when two agents meet
# head-on (each waits for the cell the other is standing on). Recovery is
# layered from cheapest to most drastic:
#
#   1. Cycle resolution (immediate): agents that wait on each other in a
#      cycle (A needs B's cell, B needs A's cell, ...) rotate one step
#      simultaneously. Occupancy is unchanged because the set of occupied
#      cells is the same before and after the rotation.
#   2. Reroute (after _REROUTE_PATIENCE blocked ticks, then periodically):
#      replan around whatever is standing in the way, if the detour is
#      still affordable on the agent's remaining battery.
#   3. Yield (after _YIELD_AFTER blocked ticks): the LOWER-ranked party
#      gives up (mission FAILED, agent heads home) so the other can pass.
#   4. Hard stop (after _HARD_STOP_AFTER blocked ticks): give up regardless
#      of rank, so a run always terminates instead of hanging.
# ----------------------------------------------------------------------
_REROUTE_PATIENCE = 3
_YIELD_AFTER = 20
_HARD_STOP_AFTER = 40

_PRIORITY_RANK: dict[MissionPriority, int] = {
    MissionPriority.CRITICAL: 0,
    MissionPriority.HIGH: 1,
    MissionPriority.MEDIUM: 2,
    MissionPriority.LOW: 3,
}
# A returning agent has no mission; it ranks below every mission.
_RETURNING_RANK = len(_PRIORITY_RANK)

Position = tuple[int, int]
StepResult = dict[str, "int | list[str]"]


def coverage_waypoints_for(target_cells: frozenset[Position]) -> tuple[Position, ...]:
    """~4 deterministic Area Watch coverage waypoints for a mission's
    target cells, in a fixed zig-zag order: top-left, top-right,
    bottom-right, bottom-left. Only meaningful when target_cells has
    more than one cell (an Area Watch mission) -- see
    _begin_area_watch_execution, the only internal caller, which uses
    this exact function for real routing.

    Public (see app/simulation/__init__.py's __all__) so the API layer
    can expose the same waypoints for display -- e.g. GET
    /scenarios/{id}'s mission list -- without recomputing or
    approximating them separately and risking drift from what the
    engine actually routes through.

    Each ideal corner is snapped to the nearest actual cell in
    target_cells (same deterministic tie-break _nearest_target_cell
    uses), so this still produces a sensible route even if
    target_cells is not a perfectly solid rectangle. Consecutive
    duplicate waypoints (e.g. a rectangle only one cell wide) are
    collapsed.
    """
    min_x = min(x for x, _ in target_cells)
    max_x = max(x for x, _ in target_cells)
    min_y = min(y for _, y in target_cells)
    max_y = max(y for _, y in target_cells)

    ideal_corners = (
        (min_x, min_y),
        (max_x, min_y),
        (max_x, max_y),
        (min_x, max_y),
    )

    waypoints: list[Position] = []
    for corner in ideal_corners:
        nearest = min(
            target_cells,
            key=lambda cell: (
                abs(cell[0] - corner[0]) + abs(cell[1] - corner[1]),
                cell[0],
                cell[1],
            ),
        )
        if not waypoints or waypoints[-1] != nearest:
            waypoints.append(nearest)

    return tuple(waypoints)


@dataclass(frozen=True)
class _Execution:
    mission_id: str | None
    route: Route | None
    progress: int
    launch_position: Position
    # Remaining Area Watch coverage waypoints still to visit *after* the
    # one `route` is currently heading to. Always empty for point
    # missions and for return-to-home executions (mission_id is None),
    # so existing construction sites are unaffected by this default.
    pending_waypoints: tuple[Position, ...] = ()
    # Total coverage waypoints for this Area Watch mission (len of the
    # full coverage_waypoints_for(...) result), constant across every
    # leg of one mission's execution. Always 1 for point missions and
    # for return-to-home executions, so get_waypoint_progress below
    # can tell a real multi-waypoint Area Watch mission apart from
    # everything else using this field alone.
    total_waypoints: int = 1


class SimulationEngine:
    def __init__(
        self,
        world: World,
        agents: AgentRegistry,
        missions: MissionRegistry,
        path_planner: PathPlanner,
    ) -> None:
        if not isinstance(world, World):
            raise TypeError(f"world must be a World instance, got {type(world).__name__}")
        if not isinstance(agents, AgentRegistry):
            raise TypeError(
                f"agents must be an AgentRegistry instance, got {type(agents).__name__}"
            )
        if not isinstance(missions, MissionRegistry):
            raise TypeError(
                f"missions must be a MissionRegistry instance, got {type(missions).__name__}"
            )
        if not isinstance(path_planner, PathPlanner):
            raise TypeError(
                f"path_planner must be a PathPlanner instance, got {type(path_planner).__name__}"
            )

        self._world = world
        self._agents = agents
        self._missions = missions
        self._path_planner = path_planner

        self._tick = 0
        self._executions: dict[str, _Execution] = {}
        # Consecutive ticks each agent has been blocked on its next cell.
        self._wait_ticks: dict[str, int] = {}
        # Counters for observability / benchmarking (see congestion_stats).
        self._stats = {"cycles_resolved": 0, "reroutes": 0, "yields": 0, "hard_stops": 0}

        # Mark every registered agent's starting cell as occupied, so
        # World.is_walkable (and therefore every other agent's route
        # planning and per-tick movement) is aware of it from tick 0 --
        # not only once that agent begins actively executing a
        # mission. Without this, an agent that has not yet started
        # executing (still IDLE, or a mission that fails at pickup and
        # releases it back to IDLE) was invisible to World's occupancy
        # tracking, since _occupy_cell was previously only ever called
        # from _begin_execution. That allowed a second agent to route
        # directly onto the first agent's stationary position -- a
        # real collision the project's multi-drone requirement does
        # not allow. This is the smallest fix that closes that gap
        # without changing per-tick movement, battery, health, or
        # mission-completion logic, all of which are unmodified.
        #
        # Two agents may legitimately share a starting cell (nothing
        # in Agent/AgentRegistry prevents it, and earlier project
        # phases did not either) -- in that case the cell is occupied
        # once, not per agent; World._occupy_cell already treats
        # "already occupied" as a normal state to guard against here,
        # not something to propagate as a construction-time error for
        # a scenario that was previously accepted without complaint.
        for agent in self._agents.list_agents():
            if not self._world._is_occupied(agent.x, agent.y):
                try:
                    self._world._occupy_cell(agent.x, agent.y)
                except ValueError:
                    # Position is an obstacle cell or otherwise
                    # unoccupiable -- leave it alone rather than fail
                    # construction; per-tick movement already handles
                    # an agent whose own state doesn't perfectly match
                    # World (e.g. AgentNotFoundError paths elsewhere)
                    # without raising, and this preserves that same
                    # tolerance for a pre-existing, out-of-band agent
                    # position at construction time.
                    pass

    def step(self) -> StepResult:
        result: StepResult = {
            "tick": self._tick,
            "moved": [],
            "waiting": [],
            "completed_missions": [],
            "failed_missions": [],
            "returned_home": [],
        }

        already_tracked = list(self._executions.keys())
        self._pick_up_assigned_missions(result)

        rotated = self._rotate_blocking_cycles(already_tracked, result)

        for agent_id in already_tracked:
            if agent_id in rotated:
                continue
            if agent_id in self._executions:
                self._advance_one(agent_id, result)

        # Forget wait counters for agents that are no longer executing.
        for agent_id in [a for a in self._wait_ticks if a not in self._executions]:
            del self._wait_ticks[agent_id]

        self._tick += 1
        return result

    def congestion_stats(self) -> dict[str, int]:
        """How often each deadlock-recovery layer has fired so far.

        Kept separate from simulation_summary() so that method's shape,
        which existing callers and tests rely on, is unchanged.
        """
        return dict(self._stats)

    def simulation_summary(self) -> dict[str, int]:
        agents = self._agents.list_agents()
        missions = self._missions.list_missions()

        return {
            "tick": self._tick,
            "agents_executing": sum(
                1 for agent in agents if agent.activity is AgentActivity.EXECUTING_MISSION
            ),
            "agents_returning": sum(
                1 for agent in agents if agent.activity is AgentActivity.RETURNING
            ),
            "missions_in_progress": sum(
                1 for mission in missions if mission.status is MissionStatus.IN_PROGRESS
            ),
            "missions_completed": sum(
                1 for mission in missions if mission.status is MissionStatus.COMPLETED
            ),
            "missions_failed": sum(
                1 for mission in missions if mission.status is MissionStatus.FAILED
            ),
        }

    def get_active_route(self, agent_id: str) -> Route | None:
        execution = self._executions.get(agent_id)
        if execution is None:
            return None
        return execution.route

    def get_waypoint_progress(self, agent_id: str) -> tuple[int, int] | None:
        """(current_waypoint, total_waypoints), 1-indexed, for an agent
        currently mid-Area-Watch-coverage -- current_waypoint is the
        waypoint execution.route is presently heading to. None for a
        point mission, a return-to-home leg (mission_id is None), or
        an agent with no active execution at all: display-only, so
        callers (the API layer) should simply omit this rather than
        treat None as an error.
        """
        execution = self._executions.get(agent_id)
        if execution is None or execution.mission_id is None or execution.total_waypoints <= 1:
            return None
        current = execution.total_waypoints - len(execution.pending_waypoints)
        return (current, execution.total_waypoints)

    def _pick_up_assigned_missions(self, result: StepResult) -> None:
        for mission in self._missions.list_missions():
            if mission.status is MissionStatus.ASSIGNED:
                self._begin_execution(mission, result)

    def _begin_execution(self, mission: Mission, result: StepResult) -> None:
        agent_id = next(iter(mission.assigned_agent_ids), None)
        if agent_id is None:
            self._fail_mission(mission, None, result)
            return

        try:
            agent = self._agents.get_agent(agent_id)
        except AgentNotFoundError:
            self._fail_mission(mission, None, result)
            return

        # An Area Watch mission is drawn on the frontend as a small
        # rectangle -- more than one target cell -- vs. a single-cell
        # point mission (see MissionConfigurator.tsx: "'watch' vs
        # 'point' is a frontend distinction only", so the backend
        # infers it the same way from target_cells rather than needing
        # a separate field). Point-mission execution below is
        # otherwise untouched.
        if len(mission.target_cells) > 1:
            self._begin_area_watch_execution(mission, agent, result)
            return

        target = self._nearest_target_cell(agent, mission)
        # The agent's own current cell is already marked occupied (see
        # __init__ -- every registered agent's starting cell is
        # occupied from construction, not only once it begins
        # executing). World.is_walkable would otherwise see the
        # agent's own start cell as unwalkable and refuse to route it
        # anywhere -- the same problem _find_path_from_agent already
        # solves for a return trip, solved here the same way:
        # release and immediately re-occupy around the two find_path
        # calls, with nothing else running in between (SimulationEngine
        # advances agents one at a time within a single tick), so the
        # cell is never actually left free for another agent to claim.
        self._world._release_cell(agent.x, agent.y)
        try:
            outbound = self._path_planner.find_path(agent.x, agent.y, target[0], target[1])
            if outbound is None:
                self._fail_mission(mission, agent, result)
                return

            return_route = self._path_planner.find_path(target[0], target[1], agent.x, agent.y)
            if (
                return_route is None
                or agent.battery_level < outbound.length + return_route.length
            ):
                self._fail_mission(mission, agent, result)
                return
        finally:
            self._world._occupy_cell(agent.x, agent.y)

        self._missions.update_status(mission.id, MissionStatus.IN_PROGRESS)
        self._agents.update_activity(agent.id, AgentActivity.EXECUTING_MISSION)
        execution = _Execution(
            mission_id=mission.id,
            route=outbound,
            progress=0,
            launch_position=(agent.x, agent.y),
        )
        if outbound.length == 0:
            self._handle_arrival(agent.id, execution, result)
        else:
            self._executions[agent.id] = execution

    def _fail_mission(self, mission: Mission, agent: Agent | None, result: StepResult) -> None:
        self._missions.update_status(mission.id, MissionStatus.FAILED)
        if agent is not None:
            self._agents.update_activity(agent.id, AgentActivity.IDLE)
            self._agents.clear_mission(agent.id)
        result["failed_missions"].append(mission.id)

    def _nearest_target_cell(self, agent: Agent, mission: Mission) -> Position:
        return min(
            mission.target_cells,
            key=lambda cell: (abs(cell[0] - agent.x) + abs(cell[1] - agent.y), cell[0], cell[1]),
        )

    def _begin_area_watch_execution(
        self, mission: Mission, agent: Agent, result: StepResult
    ) -> None:
        """Area Watch counterpart of the point-mission body of
        _begin_execution above: same collision/occupancy handling and
        the same battery-feasibility discipline, extended to a short
        deterministic sequence of coverage waypoints (coverage_waypoints_for)
        instead of one target cell.

        Only the first leg (agent -> first waypoint) is stored for
        actual execution here. Each later leg, and the final return
        leg, is recomputed fresh by the existing PathPlanner when the
        agent arrives at each waypoint -- see _begin_next_waypoint and
        _begin_return -- rather than being pre-baked into one
        artificial concatenated route. This method only performs the
        upfront feasibility check (every leg plus the return trip must
        be reachable and affordable) and kicks off the first leg.
        """
        waypoints = coverage_waypoints_for(mission.target_cells)

        # Same release/re-occupy discipline around path_planner calls
        # as the point-mission path above, for the same reason (the
        # agent's own start cell is already marked occupied).
        self._world._release_cell(agent.x, agent.y)
        try:
            legs: list[Route] = []
            cursor: Position = (agent.x, agent.y)
            for waypoint in waypoints:
                leg = self._path_planner.find_path(cursor[0], cursor[1], waypoint[0], waypoint[1])
                if leg is None:
                    self._fail_mission(mission, agent, result)
                    return
                legs.append(leg)
                cursor = waypoint

            return_route = self._path_planner.find_path(cursor[0], cursor[1], agent.x, agent.y)
            total_length = sum(leg.length for leg in legs) + (
                return_route.length if return_route is not None else 0
            )
            if return_route is None or agent.battery_level < total_length:
                self._fail_mission(mission, agent, result)
                return
        finally:
            self._world._occupy_cell(agent.x, agent.y)

        self._missions.update_status(mission.id, MissionStatus.IN_PROGRESS)
        self._agents.update_activity(agent.id, AgentActivity.EXECUTING_MISSION)
        outbound = legs[0]
        execution = _Execution(
            mission_id=mission.id,
            route=outbound,
            progress=0,
            launch_position=(agent.x, agent.y),
            pending_waypoints=tuple(waypoints[1:]),
            total_waypoints=len(waypoints),
        )
        if outbound.length == 0:
            self._handle_arrival(agent.id, execution, result)
        else:
            self._executions[agent.id] = execution

    def _advance_one(self, agent_id: str, result: StepResult) -> None:
        execution = self._executions[agent_id]

        try:
            agent = self._agents.get_agent(agent_id)
        except AgentNotFoundError:
            self._executions.pop(agent_id, None)
            return

        if agent.health_status is not HealthStatus.ONLINE:
            self._abort_due_to_health(agent, execution, result)
            return

        if execution.route is None:
            self._retry_route(agent, execution, result)
            return

        next_index = execution.progress + 1
        next_cell = execution.route.cells[next_index]

        if not self._world.is_walkable(*next_cell):
            self._handle_blocked(agent, execution, next_cell, result)
            return

        self._wait_ticks.pop(agent_id, None)
        self._world._release_cell(agent.x, agent.y)
        self._world._occupy_cell(*next_cell)
        self._agents.update_position(agent_id, next_cell[0], next_cell[1])
        self._agents.update_battery(agent_id, agent.battery_level - _MOVE_COST)
        result["moved"].append(agent_id)

        if next_index == len(execution.route.cells) - 1:
            self._handle_arrival(agent_id, execution, result)
        else:
            self._executions[agent_id] = replace(execution, progress=next_index)

    # ------------------------------------------------------------------
    # Congestion handling
    # ------------------------------------------------------------------

    def _next_cell_of(self, agent_id: str) -> Position | None:
        """The cell an executing, healthy agent wants to enter this tick,
        or None if it has no such move (no route, offline, unknown).
        """
        execution = self._executions.get(agent_id)
        if execution is None or execution.route is None:
            return None
        try:
            agent = self._agents.get_agent(agent_id)
        except AgentNotFoundError:
            return None
        if agent.health_status is not HealthStatus.ONLINE:
            return None
        next_index = execution.progress + 1
        if next_index >= len(execution.route.cells):
            return None
        return execution.route.cells[next_index]

    def _rotate_blocking_cycles(self, agent_ids: list[str], result: StepResult) -> set[str]:
        """Detect agents blocked in a cycle and move them all one step.

        Build a wait-for graph: agent A -> agent B when A's next cell is
        currently occupied by B and B is itself trying to move. Each
        agent waits on at most one other, so every cycle is found by
        following edges. A cycle can never untangle by waiting, but it
        CAN be resolved by moving every member simultaneously: the set
        of occupied cells is identical before and after, so World
        occupancy needs no update.

        A 2-cycle is two agents swapping cells (their paths cross on an
        edge). That is only allowed when both are drones, on the modeling
        assumption that aerial platforms deconflict by altitude. Cycles
        of three or more are a pure rotation (no edge is crossed) and are
        allowed for every platform type. Ground platforms head-on in a
        corridor therefore fall through to reroute / yield instead.

        Returns the ids of agents that moved here, so step() skips them.
        """
        wanted: dict[str, Position] = {}
        for agent_id in agent_ids:
            cell = self._next_cell_of(agent_id)
            if cell is not None:
                wanted[agent_id] = cell
        if len(wanted) < 2:
            return set()

        occupant = {(a.x, a.y): a.id for a in self._agents.list_agents()}
        waits_for: dict[str, str] = {}
        for agent_id, cell in wanted.items():
            blocker = occupant.get(cell)
            if blocker is not None and blocker != agent_id and blocker in wanted:
                waits_for[agent_id] = blocker

        cycles: list[list[str]] = []
        visited: set[str] = set()
        for start in sorted(waits_for):  # sorted: deterministic cycle order
            walk: list[str] = []
            index: dict[str, int] = {}
            node = start
            while node in waits_for and node not in visited:
                if node in index:
                    cycles.append(walk[index[node] :])
                    break
                index[node] = len(walk)
                walk.append(node)
                node = waits_for[node]
            visited.update(walk)

        moved: set[str] = set()
        for cycle in cycles:
            members = [self._agents.get_agent(a) for a in cycle]
            if len(cycle) == 2 and not all(m.platform_type is PlatformType.DRONE for m in members):
                continue
            if any(m.battery_level < _MOVE_COST for m in members):
                continue

            for member in members:
                cell = wanted[member.id]
                self._agents.update_position(member.id, cell[0], cell[1])
                self._agents.update_battery(member.id, member.battery_level - _MOVE_COST)
                result["moved"].append(member.id)
                self._wait_ticks.pop(member.id, None)
                moved.add(member.id)
            for member in members:
                execution = self._executions[member.id]
                next_index = execution.progress + 1
                if next_index == len(execution.route.cells) - 1:
                    self._handle_arrival(member.id, execution, result)
                else:
                    self._executions[member.id] = replace(execution, progress=next_index)
            self._stats["cycles_resolved"] += 1
        return moved

    def _handle_blocked(
        self, agent: Agent, execution: _Execution, blocked_cell: Position, result: StepResult
    ) -> None:
        """An agent's next cell is occupied: wait, and escalate if the
        blockage persists. See the "Congestion handling" comment above.
        """
        waited = self._wait_ticks.get(agent.id, 0) + 1
        self._wait_ticks[agent.id] = waited

        if waited >= _HARD_STOP_AFTER:
            self._stats["hard_stops"] += 1
            self._abandon(agent, execution, result)
            return
        if waited >= _YIELD_AFTER and self._should_yield(agent, execution, blocked_cell):
            self._stats["yields"] += 1
            self._abandon(agent, execution, result)
            return
        if waited % _REROUTE_PATIENCE == 0:
            self._try_reroute(agent, execution)
        result["waiting"].append(agent.id)

    def _try_reroute(self, agent: Agent, execution: _Execution) -> None:
        """Replan around current occupants if the detour is affordable.

        find_path already treats occupied cells as impassable, so any
        route it returns avoids whoever is blocking. The detour is only
        taken if the agent can still afford it PLUS every remaining leg
        of the mission and the trip home: battery is never allowed to go
        negative (AgentRegistry.update_battery would raise).
        """
        goal = execution.route.cells[-1]
        # The agent's own cell is marked occupied; free it while planning
        # (same discipline as _find_path_from_agent) so the trip home can
        # end on a launch cell the agent has not yet left.
        self._world._release_cell(agent.x, agent.y)
        try:
            route = self._path_planner.find_path(agent.x, agent.y, goal[0], goal[1])
            remaining = None if route is None else self._cost_after(goal, execution)
        finally:
            self._world._occupy_cell(agent.x, agent.y)
        if route is None or route.length == 0 or remaining is None:
            return
        if agent.battery_level < route.length + remaining:
            return
        self._executions[agent.id] = replace(execution, route=route, progress=0)
        self._stats["reroutes"] += 1

    def _cost_after(self, goal: Position, execution: _Execution) -> int | None:
        """Moves still needed after reaching `goal`: later coverage
        waypoints, then the trip back to the launch position for a
        mission leg. 0 for a return leg. None if any leg is unreachable.
        """
        legs = list(execution.pending_waypoints)
        if execution.mission_id is not None:
            legs.append(execution.launch_position)
        cursor = goal
        total = 0
        for target in legs:
            leg = self._path_planner.find_path(cursor[0], cursor[1], target[0], target[1])
            if leg is None:
                return None
            total += leg.length
            cursor = target
        return total

    def _rank(self, agent_id: str, execution: _Execution) -> tuple[int, str]:
        """Lower tuple = higher rank: mission priority, then agent id as
        a deterministic tie-break. A returning agent ranks last."""
        if execution.mission_id is None:
            return (_RETURNING_RANK, agent_id)
        mission = self._missions.get_mission(execution.mission_id)
        return (_PRIORITY_RANK[mission.priority], agent_id)

    def _should_yield(self, agent: Agent, execution: _Execution, blocked_cell: Position) -> bool:
        """True if this agent should be the one to give way.

        A blocker that is not moving (parked, or stuck without a route)
        will never clear by itself, so waiting longer is pointless. Two
        agents that are both moving are ranked; only the lower-ranked
        one yields, so a mutual blockage costs one mission, not two.
        """
        blocker = next(
            (a for a in self._agents.list_agents() if (a.x, a.y) == blocked_cell), None
        )
        if blocker is None:
            return True
        blocker_execution = self._executions.get(blocker.id)
        if blocker_execution is None or blocker_execution.route is None:
            return True
        return self._rank(agent.id, execution) > self._rank(blocker.id, blocker_execution)

    def _abandon(self, agent: Agent, execution: _Execution, result: StepResult) -> None:
        """Give up on a blocked execution so the run can make progress.

        A mission leg: the mission FAILS and the agent heads home. A
        return leg that can never complete: the agent is left idle
        where it stands (it is physically still there, so its cell
        stays occupied).
        """
        self._wait_ticks.pop(agent.id, None)
        if execution.mission_id is not None:
            self._missions.update_status(execution.mission_id, MissionStatus.FAILED)
            result["failed_missions"].append(execution.mission_id)
            self._begin_return(agent.id, execution, result)
            return
        self._agents.update_activity(agent.id, AgentActivity.IDLE)
        self._agents.clear_mission(agent.id)
        self._executions.pop(agent.id, None)

    def _abort_due_to_health(
        self, agent: Agent, execution: _Execution, result: StepResult
    ) -> None:
        self._world._release_cell(agent.x, agent.y)
        if execution.mission_id is not None:
            self._missions.update_status(execution.mission_id, MissionStatus.FAILED)
            result["failed_missions"].append(execution.mission_id)
        self._executions.pop(agent.id, None)

    def _retry_route(self, agent: Agent, execution: _Execution, result: StepResult) -> None:
        route = self._find_path_or_static(agent, execution.launch_position)
        if route is None:
            waited = self._wait_ticks.get(agent.id, 0) + 1
            self._wait_ticks[agent.id] = waited
            if waited >= _HARD_STOP_AFTER:
                self._stats["hard_stops"] += 1
                self._abandon(agent, execution, result)
                return
            result["waiting"].append(agent.id)
            return
        self._wait_ticks.pop(agent.id, None)
        self._executions[agent.id] = replace(execution, route=route, progress=0)

    def _handle_arrival(self, agent_id: str, execution: _Execution, result: StepResult) -> None:
        if execution.mission_id is not None:
            if execution.pending_waypoints:
                self._begin_next_waypoint(agent_id, execution, result)
                return
            self._missions.update_status(execution.mission_id, MissionStatus.COMPLETED)
            result["completed_missions"].append(execution.mission_id)
            self._begin_return(agent_id, execution, result)
        else:
            agent = self._agents.get_agent(agent_id)
            self._world._release_cell(agent.x, agent.y)
            self._agents.update_activity(agent_id, AgentActivity.IDLE)
            self._agents.clear_mission(agent_id)
            self._executions.pop(agent_id, None)
            result["returned_home"].append(agent_id)

    def _begin_next_waypoint(
        self, agent_id: str, execution: _Execution, result: StepResult
    ) -> None:
        """Advance an in-progress Area Watch mission to its next
        coverage waypoint, recomputing that one leg fresh via
        _find_path_from_agent -- the same release/re-occupy-around-
        find_path pattern _retry_route and _begin_return already use
        for the return trip, applied here between coverage legs.
        """
        agent = self._agents.get_agent(agent_id)
        next_waypoint, *rest = execution.pending_waypoints
        route = self._find_path_or_static(agent, next_waypoint)

        if route is None:
            # Mirrors _abort_due_to_health's shape: the agent can no
            # longer reach the next coverage waypoint mid-route, so
            # fail the mission the same way a blocked leg would have
            # failed it before departure in _begin_area_watch_execution.
            self._world._release_cell(agent.x, agent.y)
            if execution.mission_id is not None:
                self._missions.update_status(execution.mission_id, MissionStatus.FAILED)
                result["failed_missions"].append(execution.mission_id)
            self._executions.pop(agent_id, None)
            return

        next_execution = _Execution(
            mission_id=execution.mission_id,
            route=route,
            progress=0,
            launch_position=execution.launch_position,
            pending_waypoints=tuple(rest),
            total_waypoints=execution.total_waypoints,
        )
        if route.length == 0:
            self._handle_arrival(agent_id, next_execution, result)
        else:
            self._executions[agent_id] = next_execution

    def _begin_return(self, agent_id: str, execution: _Execution, result: StepResult) -> None:
        agent = self._agents.get_agent(agent_id)

        if (agent.x, agent.y) == execution.launch_position:
            self._world._release_cell(agent.x, agent.y)
            self._agents.update_activity(agent_id, AgentActivity.IDLE)
            self._agents.clear_mission(agent_id)
            self._executions.pop(agent_id, None)
            result["returned_home"].append(agent_id)
            return

        self._agents.update_activity(agent_id, AgentActivity.RETURNING)
        self._agents.clear_mission(agent_id)

        return_route = self._find_path_or_static(agent, execution.launch_position)
        if return_route is None:
            self._executions[agent_id] = _Execution(
                mission_id=None, route=None, progress=0, launch_position=execution.launch_position
            )
            result["waiting"].append(agent_id)
            return

        self._executions[agent_id] = _Execution(
            mission_id=None,
            route=return_route,
            progress=0,
            launch_position=execution.launch_position,
        )

    def _find_path_from_agent(self, agent: Agent, goal: Position) -> Route | None:
        self._world._release_cell(agent.x, agent.y)
        try:
            return self._path_planner.find_path(agent.x, agent.y, goal[0], goal[1])
        finally:
            self._world._occupy_cell(agent.x, agent.y)

    def _find_path_or_static(self, agent: Agent, goal: Position) -> Route | None:
        """Like _find_path_from_agent, but if other agents currently
        wall off every route, fall back to the route that ignores agent
        positions (obstacles still block).

        In a one-cell-wide corridor the agent coming the other way is
        always "in the way", so an occupancy-aware search never finds a
        route home and the agent would sit there until the hard stop.
        Following the static route instead lets the congestion handling
        (swap / reroute / yield) deal with the other agent as it is met.
        The static route is never longer than an occupancy-aware one, so
        it stays within the battery budget the launch check established.
        """
        route = self._find_path_from_agent(agent, goal)
        if route is not None:
            return route
        return self._path_planner.find_path(
            agent.x, agent.y, goal[0], goal[1], ignore_occupancy=True
        )
