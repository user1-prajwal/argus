import { useCallback, useEffect, useRef, useState } from "react";
import {
  ApiError,
  createGeoScenario,
  getAgentRoute,
  getMetrics,
  getScenario,
  startScenario,
  stepScenario,
} from "../api/client";
import type { GeoBounds } from "../geo/coordinates";
import type {
  AgentCreate,
  AgentOut,
  AgentRouteResponse,
  MetricsResponse,
  MissionCreate,
  ScenarioStateResponse,
  StepResponse,
} from "../types/argus";

export type ControlAction = "start" | "step" | "run" | "reset" | null;

/** Delay between ticks during Run's visible playback, per the product
 * decision that Run must be watchable, not an instant jump to the
 * final state. Divided by the user-selected playback speed (see
 * DEFAULT_PLAYBACK_SPEED / setPlaybackSpeed below) — 1x plays at this
 * rate, 2x plays twice as fast, 0.5x half as fast. */
const PLAYBACK_TICK_DELAY_MS = 400;

/** Available Run playback speeds, and the multiplier applied to
 * PLAYBACK_TICK_DELAY_MS at each. Exported so ControlBar can render
 * one button per option without duplicating this list. */
export const PLAYBACK_SPEEDS = [0.5, 1, 2, 4] as const;
export type PlaybackSpeed = (typeof PLAYBACK_SPEEDS)[number];
const DEFAULT_PLAYBACK_SPEED: PlaybackSpeed = 1;

function delay(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

/**
 * Activities for which SimulationEngine may have an active route
 * tracked (see app/simulation/engine.py's _Execution/_executions:
 * only agents currently EXECUTING_MISSION or RETURNING are ever keyed
 * in self._executions). Fetching the route for any other activity
 * would always 404, so this list is only an optimization to skip
 * requests that are known in advance to have nothing to return.
 */
const ACTIVITIES_WITH_POSSIBLE_ROUTE = new Set(["EXECUTING_MISSION", "RETURNING"]);

interface ScenarioHookState {
  sessionId: string | null;
  state: ScenarioStateResponse | null;
  metrics: MetricsResponse | null;
  routes: Map<string, AgentRouteResponse>;
  lastStepResult: StepResponse | null;
  /** True only while a scenario is actively being created (Overpass
   * fetch + World generation on the backend) — distinct from
   * pendingAction, which covers start/step/reset once a session
   * already exists. */
  creating: boolean;
  pendingAction: ControlAction;
  /** True for the whole duration of Run's tick-by-tick playback loop,
   * not just a single in-flight request — distinct from pendingAction
   * so Step/Run/Reset can each be disabled for the right reason. */
  isPlaying: boolean;
  /** Current Run playback speed multiplier (see PLAYBACK_SPEEDS) —
   * purely a UI setting, changeable mid-run; does not affect Step,
   * which always applies exactly one real tick immediately. */
  playbackSpeed: PlaybackSpeed;
  error: string | null;
}

const initialState: ScenarioHookState = {
  sessionId: null,
  state: null,
  metrics: null,
  routes: new Map(),
  lastStepResult: null,
  creating: false,
  pendingAction: null,
  isPlaying: false,
  playbackSpeed: DEFAULT_PLAYBACK_SPEED,
  error: null,
};

/**
 * Owns one scenario session end-to-end: creation from a real
 * geographic operating area, state refresh, and the four control
 * actions. There is no fixed/fake demo scenario — every session comes
 * from POST /scenarios/geo, built from real OpenStreetMap building
 * data for whatever bounding box the caller supplies (see
 * components/OperatingAreaSelector.tsx for how that bounding box is
 * chosen).
 *
 * Every action here is a direct call to one API endpoint followed by
 * a state refresh from GET /scenarios/{id} — this hook never computes
 * simulation results itself, it only re-reads what the backend
 * already decided (docs/api-model.md, "Responsibilities"). Route
 * geometry is the same: fetched from
 * GET /scenarios/{id}/agents/{agent_id}/route, never computed here.
 */
export function useScenario() {
  const [hookState, setHookState] = useState<ScenarioHookState>(initialState);
  // Avoids setting state after unmount if a request resolves late.
  const mountedRef = useRef(true);
  // Read inside runPlayback's while loop so a speed change made while
  // Run is already in progress takes effect on the very next tick,
  // instead of only applying the next time Run is started. hookState
  // alone would work for that too, but this avoids re-subscribing the
  // running loop to state on every speed change.
  const speedRef = useRef<PlaybackSpeed>(DEFAULT_PLAYBACK_SPEED);
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  // The bounds/dimensions/agents the CURRENT session was created
  // from, kept outside React state (a ref, not hookState) because it
  // is read-only bookkeeping this hook needs internally (for
  // addMissionAndRecreate to reuse the same area and preserve the
  // already-connected fleet) rather than something a component
  // renders directly -- components read bounds from
  // hookState.state.geo_bounds instead, which is the backend's own
  // echoed-back value, not this local copy.
  const currentAreaRef = useRef<{
    bounds: GeoBounds;
    worldWidth: number;
    worldHeight: number;
    agents: AgentCreate[];
  } | null>(null);

  const refresh = useCallback(async (sessionId: string) => {
    const [state, metrics] = await Promise.all([
      getScenario(sessionId),
      getMetrics(sessionId),
    ]);
    if (!mountedRef.current) return state;

    // Fetch the real backend route for every agent that could plausibly
    // have one, in parallel. Agents with no active route resolve to
    // null (see api/client.ts's getAgentRoute) and are simply omitted
    // from the map rather than treated as an error.
    const candidateAgents = state.agents.filter((agent: AgentOut) =>
      ACTIVITIES_WITH_POSSIBLE_ROUTE.has(agent.activity),
    );
    const routeResults = await Promise.all(
      candidateAgents.map((agent: AgentOut) => getAgentRoute(sessionId, agent.id)),
    );
    if (!mountedRef.current) return state;

    const routes = new Map<string, AgentRouteResponse>();
    for (const route of routeResults) {
      if (route) routes.set(route.agent_id, route);
    }

    setHookState((prev: ScenarioHookState) => ({ ...prev, state, metrics, routes }));
    return state;
  }, []);

  // A generation counter, bumped on every reset or new area creation.
  // A running playback loop captures the generation it started under
  // and checks it between every await — if the generation has moved
  // on (a new/reset session is now in play), the old loop stops for
  // good rather than resuming against a session that no longer
  // exists. A plain boolean flag can't do this safely: flipping it
  // back to false for the new session would also un-cancel a stale
  // loop still winding down from the old one.
  const generationRef = useRef(0);
  useEffect(() => {
    return () => {
      generationRef.current += 1;
    };
  }, []);

  /**
   * Creates a new scenario from a real geographic operating area —
   * the only way a session comes into existence in this console.
   * Calls POST /scenarios/geo with the given bounds and the
   * user-configured fleet (see backend/app/geo/scenario_builder.py:
   * queries Overpass for real building footprints inside bounds,
   * builds a World with obstacles matching them, and creates exactly
   * the agents given here — zero, one, or many; there is no automatic
   * fallback fleet). See components/FleetConfigurator.tsx for where
   * `agents` comes from, and components/MissionConfigurator.tsx for
   * where `extraMissions` comes from.
   *
   * Returns the created session id on success, or null on failure —
   * callers that need to act on the session immediately after
   * creation (see startAfterCreate below) cannot rely on hookState
   * having propagated yet, since this function's own setHookState
   * calls do not take effect within the same synchronous continuation.
   */
  const createFromArea = useCallback(
    async (
      bounds: GeoBounds,
      worldWidth = 40,
      worldHeight = 40,
      agents: AgentCreate[] = [],
      extraMissions: MissionCreate[] = [],
    ): Promise<string | null> => {
      generationRef.current += 1;
      setHookState({ ...initialState, creating: true });
      currentAreaRef.current = { bounds, worldWidth, worldHeight, agents };

      try {
        const created = await createGeoScenario({
          south: bounds.south,
          west: bounds.west,
          north: bounds.north,
          east: bounds.east,
          world_width: worldWidth,
          world_height: worldHeight,
          agents,
          missions: extraMissions,
        });
        if (!mountedRef.current) return null;
        setHookState((prev: ScenarioHookState) => ({
          ...prev,
          sessionId: created.session_id,
        }));
        await refresh(created.session_id);
        if (!mountedRef.current) return null;
        setHookState((prev: ScenarioHookState) => ({
          ...prev,
          creating: false,
          error: created.map_warning ?? null,
        }));
        return created.session_id;
      } catch (err) {
        if (!mountedRef.current) return null;
        setHookState((prev: ScenarioHookState) => ({
          ...prev,
          creating: false,
          error:
            err instanceof ApiError
              ? err.detail
              : "Failed to create scenario from this operating area.",
        }));
        return null;
      }
    },
    [refresh],
  );

  /**
   * Creates the scenario from an operating area (see createFromArea)
   * and, on success, immediately calls Start on the newly created
   * session — the combined action MissionConfigurator.tsx's "Start"
   * button performs, since this project's flow has missions submitted
   * together with fleet/area at creation time (see
   * backend/app/api/routes.py's create_geo_scenario: there is no
   * separate "add missions to an existing session" endpoint). Calls
   * the real POST /scenarios/{id}/start endpoint directly with the
   * session id createFromArea returned, rather than going through
   * runAction/hookState.sessionId, which would still hold the
   * previous (or null) session id within this same synchronous
   * continuation -- see createFromArea's own doc comment for why.
   */
  const createAreaAndStart = useCallback(
    async (
      bounds: GeoBounds,
      worldWidth: number,
      worldHeight: number,
      agents: AgentCreate[],
      missions: MissionCreate[],
    ) => {
      const sessionId = await createFromArea(bounds, worldWidth, worldHeight, agents, missions);
      if (!sessionId || !mountedRef.current) return;

      setHookState((prev: ScenarioHookState) => ({ ...prev, pendingAction: "start" }));
      try {
        await startScenario(sessionId);
        await refresh(sessionId);
        if (!mountedRef.current) return;
        setHookState((prev: ScenarioHookState) => ({ ...prev, pendingAction: null }));
      } catch (err) {
        if (!mountedRef.current) return;
        setHookState((prev: ScenarioHookState) => ({
          ...prev,
          pendingAction: null,
          error: err instanceof ApiError ? err.detail : "Failed to start scenario.",
        }));
      }
    },
    [createFromArea, refresh],
  );

  const runAction = useCallback(
    async (action: Exclude<ControlAction, "run" | null>) => {
      if (action === "reset") {
        generationRef.current += 1;
        setHookState(initialState);
        currentAreaRef.current = null;
        return;
      }

      const sessionId = hookState.sessionId;
      if (!sessionId) return;

      setHookState((prev: ScenarioHookState) => ({ ...prev, pendingAction: action, error: null }));
      try {
        if (action === "start") {
          await startScenario(sessionId);
        } else if (action === "step") {
          const result = await stepScenario(sessionId);
          if (!mountedRef.current) return;
          setHookState((prev: ScenarioHookState) => ({ ...prev, lastStepResult: result }));
        }
        await refresh(sessionId);
        if (!mountedRef.current) return;
        setHookState((prev: ScenarioHookState) => ({ ...prev, pendingAction: null }));
      } catch (err) {
        if (!mountedRef.current) return;
        setHookState((prev: ScenarioHookState) => ({
          ...prev,
          pendingAction: null,
          error:
            err instanceof ApiError
              ? err.detail
              : `Failed to ${action} scenario.`,
        }));
      }
    },
    [hookState.sessionId, refresh],
  );

  /**
   * Visible tick-by-tick playback: repeatedly calls
   * POST /scenarios/{id}/step (never /run), applying each tick's real
   * result to the UI and waiting between ticks so the simulation is
   * watchable. Stops when the backend reports phase "settled", when
   * reset()/createFromArea() starts a new generation, on unmount, or
   * on the first error. Every position and status shown during
   * playback comes directly from that tick's step() response and the
   * refresh() that follows it — nothing here is animated,
   * interpolated, or computed locally.
   */
  const runPlayback = useCallback(async () => {
    const sessionId = hookState.sessionId;
    if (!sessionId || hookState.isPlaying) return;

    const generation = generationRef.current;
    const stillCurrent = () =>
      mountedRef.current && generationRef.current === generation;

    setHookState((prev: ScenarioHookState) => ({ ...prev, isPlaying: true, error: null }));

    try {
      while (true) {
        if (!stillCurrent()) return;

        const result = await stepScenario(sessionId);
        if (!stillCurrent()) return;
        setHookState((prev: ScenarioHookState) => ({ ...prev, lastStepResult: result }));

        const latestState = await refresh(sessionId);
        if (!stillCurrent()) return;

        if (latestState?.phase === "settled") {
          break;
        }

        await delay(PLAYBACK_TICK_DELAY_MS / speedRef.current);
        if (!stillCurrent()) return;
      }
    } catch (err) {
      if (!stillCurrent()) return;
      setHookState((prev: ScenarioHookState) => ({
        ...prev,
        isPlaying: false,
        error: err instanceof ApiError ? err.detail : "Failed to run scenario.",
      }));
      return;
    }

    if (!stillCurrent()) return;
    setHookState((prev: ScenarioHookState) => ({ ...prev, isPlaying: false }));
  }, [hookState.sessionId, hookState.isPlaying, refresh]);

  /**
   * Recreates the session with one additional mission included,
   * targeting the given World cell — used by a map click while the
   * scenario is not_started (see App.tsx / GeoMap.tsx's onMapClick).
   * There is no endpoint to add a mission to an already-created
   * session (see backend/app/api/routes.py's create_geo_scenario doc
   * comment for the full reasoning), so this recreates the scenario
   * from the SAME operating area (bounds/world size) AND the SAME
   * already-connected fleet the current session was built from, plus
   * the new mission — connecting a fleet is a separate, deliberate
   * step (FleetConfigurator.tsx's "Connect Fleet") and adding a
   * mission afterward must not silently discard it. Regenerating from
   * the same bounds queries Overpass again but produces an equivalent
   * World deterministically from the same real building data (see
   * backend/app/geo/conversion.py) — the obstacles the user sees stay
   * consistent with what they already saw. Only valid before Start —
   * the caller is responsible for not offering this once phase is no
   * longer not_started, since starting has already committed the
   * previous session's agents to their assignments.
   */
  const addMissionAndRecreate = useCallback(
    async (mission: MissionCreate) => {
      const area = currentAreaRef.current;
      if (!area) return;
      await createFromArea(area.bounds, area.worldWidth, area.worldHeight, area.agents, [
        mission,
      ]);
    },
    [createFromArea],
  );

  const setPlaybackSpeed = useCallback((speed: PlaybackSpeed) => {
    speedRef.current = speed;
    setHookState((prev: ScenarioHookState) => ({ ...prev, playbackSpeed: speed }));
  }, []);

  return {
    ...hookState,
    createFromArea,
    createAreaAndStart,
    start: () => runAction("start"),
    step: () => runAction("step"),
    run: () => runPlayback(),
    reset: () => runAction("reset"),
    addMissionAndRecreate,
    setPlaybackSpeed,
    dismissError: () => setHookState((prev: ScenarioHookState) => ({ ...prev, error: null })),
  };
}
