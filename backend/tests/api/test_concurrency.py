"""Concurrency and session-store tests.

FastAPI runs these synchronous handlers on a thread pool, so concurrent
requests for the same session really do run in parallel threads. Before
per-session locking, concurrent POST /step calls interleaved inside
SimulationEngine.step() and crashed with "Cell (x, y) is already
occupied" (HTTP 500) or produced duplicated tick numbers.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from app.api.main import app
from app.api.routes import _store
from app.api.session import SessionStore


def _busy_scenario() -> dict:
    return {
        "world": {"width": 60, "height": 60},
        "obstacles": [],
        "agents": [
            {
                "id": f"a{i}",
                "platform_type": "DRONE",
                "x": i,
                "y": 0,
                "battery_level": 100,
                "capabilities": [],
            }
            for i in range(6)
        ],
        "missions": [
            {
                "id": f"m{i}",
                "name": f"m{i}",
                "description": "d",
                "priority": "MEDIUM",
                "target_cells": [[50 - i, 50]],
                "required_capabilities": [],
            }
            for i in range(6)
        ],
    }


def test_concurrent_steps_on_one_session_are_serialized() -> None:
    client = TestClient(app, raise_server_exceptions=False)
    session_id = client.post("/scenarios", json=_busy_scenario()).json()["session_id"]
    client.post(f"/scenarios/{session_id}/start")

    def step(_: int):
        response = client.post(f"/scenarios/{session_id}/step")
        return response.status_code, (response.json()["tick"] if response.status_code == 200 else None)

    with ThreadPoolExecutor(max_workers=16) as pool:
        outcomes = list(pool.map(step, range(40)))

    assert all(status == 200 for status, _ in outcomes), "no request may 500"
    ticks = [tick for _, tick in outcomes]
    assert len(set(ticks)) == len(ticks), "each step must get its own tick number"
    assert sorted(ticks) == list(range(40))
    assert client.get(f"/scenarios/{session_id}").json()["tick"] == 40


def test_reads_during_writes_do_not_fail() -> None:
    client = TestClient(app, raise_server_exceptions=False)
    session_id = client.post("/scenarios", json=_busy_scenario()).json()["session_id"]
    client.post(f"/scenarios/{session_id}/start")

    def work(i: int) -> int:
        if i % 2:
            return client.post(f"/scenarios/{session_id}/step").status_code
        return client.get(f"/scenarios/{session_id}").status_code

    with ThreadPoolExecutor(max_workers=16) as pool:
        statuses = list(pool.map(work, range(60)))

    assert set(statuses) == {200}


class TestSessionStoreBounds:
    @staticmethod
    def _make(store: SessionStore):
        # Real session objects are heavy; the store only needs distinct
        # ids, so build them through the public create() with stand-ins.
        from app.agent import AgentRegistry
        from app.mission import MissionRegistry
        from app.path_planner import PathPlanner
        from app.planning import PlanningEngine
        from app.simulation import SimulationEngine
        from app.world import World

        world, agents, missions = World(3, 3), AgentRegistry(), MissionRegistry()
        planner = PathPlanner(world)
        return store.create(
            world=world,
            agents=agents,
            missions=missions,
            planning_engine=PlanningEngine(world, agents, missions, planner),
            path_planner=planner,
            simulation_engine=SimulationEngine(world, agents, missions, planner),
        )

    def test_oldest_session_is_evicted_beyond_the_cap(self) -> None:
        store = SessionStore(max_sessions=2)
        first, second, third = (self._make(store) for _ in range(3))
        assert store.get(first.session_id) is None
        assert store.get(second.session_id) is second
        assert store.get(third.session_id) is third
        assert len(store) == 2

    def test_recently_used_session_survives_eviction(self) -> None:
        store = SessionStore(max_sessions=2)
        first, second = self._make(store), self._make(store)
        assert store.get(first.session_id) is first  # touch -> now most recent
        third = self._make(store)
        assert store.get(second.session_id) is None  # the stale one went
        assert store.get(first.session_id) is first
        assert store.get(third.session_id) is third

    def test_cap_must_be_positive(self) -> None:
        with pytest.raises(ValueError):
            SessionStore(max_sessions=0)

    def test_evicted_session_is_a_404_over_http(self) -> None:
        client = TestClient(app)
        payload = {"world": {"width": 5, "height": 5}, "obstacles": [], "agents": [], "missions": []}
        session_id = client.post("/scenarios", json=payload).json()["session_id"]
        _store._sessions.pop(session_id)
        assert client.get(f"/scenarios/{session_id}").status_code == 404
