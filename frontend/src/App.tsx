// import { useMemo, useState } from "react";
// import { AgentDetailPanel } from "./components/AgentDetailPanel";
// import { ControlBar } from "./components/ControlBar";
// import { ErrorBanner } from "./components/ErrorBanner";
// import { FleetConfigurator } from "./components/FleetConfigurator";
// import { GeoMap } from "./components/GeoMap";
// import { Header } from "./components/Header";
// import { MapLegend } from "./components/MapLegend";
// import { MissionConfigurator } from "./components/MissionConfigurator";
// import { MissionDetailPanel } from "./components/MissionDetailPanel";
// import { OperatingAreaSelector } from "./components/OperatingAreaSelector";
// import { OperationsPanel } from "./components/OperationsPanel";
// import { useScenario } from "./hooks/useScenario";
// import { useSelection } from "./hooks/useSelection";
// import type { GeoBounds, LatLng } from "./geo/coordinates";
// import type { AgentCreate, AgentOut, MissionCreate, MissionOut } from "./types/argus";
// import "./App.css";

// const WORLD_WIDTH = 40;
// const WORLD_HEIGHT = 40;

// /** Pre-session UI stage. Purely local — none of these stages have a
//  * session yet, so there is nothing for useScenario to own here. The
//  * session itself only comes into existence once "Start" in
//  * MissionConfigurator actually calls createAreaAndStart, submitting
//  * the operating area, fleet, and every configured mission together in
//  * one request. */
// type PreSessionStage = "select-area" | "configure-fleet" | "configure-missions";

// /**
//  * Turn two clicked corners into a normalized GeoBounds (south/west as
//  * the minimums, north/east as the maximums) — the user can click the
//  * corners in any order, so this does not assume which one came first
//  * is the southwest corner.
//  */
// function boundsFromTwoCorners(a: LatLng, b: LatLng): GeoBounds {
//   return {
//     south: Math.min(a.lat, b.lat),
//     north: Math.max(a.lat, b.lat),
//     west: Math.min(a.lng, b.lng),
//     east: Math.max(a.lng, b.lng),
//   };
// }

// export function App() {
//   const {
//     sessionId,
//     state,
//     metrics,
//     routes,
//     lastStepResult,
//     creating,
//     pendingAction,
//     isPlaying,
//     error,
//     createAreaAndStart,
//     step,
//     run,
//     reset,
//     dismissError,
//   } = useScenario();

//   const { selection, selectAgent, selectMission, clear } = useSelection();

//   // Operating-area selection state — lives here (not in useScenario)
//   // because it is pure UI-in-progress state with no backend
//   // counterpart until Start actually creates a session.
//   const [stage, setStage] = useState<PreSessionStage>("select-area");
//   const [firstCorner, setFirstCorner] = useState<LatLng | null>(null);
//   const [draftArea, setDraftArea] = useState<GeoBounds | null>(null);

//   // Fleet-configuration state — the drones the user has added so far,
//   // and the most recent map click awaiting attachment to a new drone.
//   // Also purely local until Start fires.
//   const [configuredDrones, setConfiguredDrones] = useState<AgentCreate[]>([]);
//   const [pendingDronePosition, setPendingDronePosition] = useState<{
//     x: number;
//     y: number;
//   } | null>(null);

//   // Mission-configuration state — mirrors the fleet state above
//   // exactly. Multiple missions are staged here and submitted together
//   // with the fleet in one POST /scenarios/geo call.
//   const [configuredMissions, setConfiguredMissions] = useState<MissionCreate[]>(
//     [],
//   );
//   const [pendingMissionPosition, setPendingMissionPosition] = useState<{
//     x: number;
//     y: number;
//   } | null>(null);
//   const [starting, setStarting] = useState(false);

//   const hasSession = sessionId !== null;

//   const handleAreaCornerClick = (latLng: LatLng) => {
//     if (!firstCorner) {
//       setFirstCorner(latLng);
//       return;
//     }
//     setDraftArea(boundsFromTwoCorners(firstCorner, latLng));
//   };

//   const handleClearArea = () => {
//     setFirstCorner(null);
//     setDraftArea(null);
//   };

//   /** "Confirm area" advances to fleet configuration — nothing is sent
//    * to the backend yet. */
//   const handleConfirmArea = () => {
//     setStage("configure-fleet");
//   };

//   const handleDronePositionClick = (cell: { x: number; y: number }) => {
//     setPendingDronePosition(cell);
//   };

//   const handleAddDrone = (drone: AgentCreate) => {
//     setConfiguredDrones((prev: AgentCreate[]) => [...prev, drone]);
//     setPendingDronePosition(null);
//   };

//   const handleRemoveDrone = (id: string) => {
//     setConfiguredDrones((prev: AgentCreate[]) => prev.filter((d: AgentCreate) => d.id !== id));
//   };

//   const handleBackToAreaSelection = () => {
//     setStage("select-area");
//   };

//   /** "Connect Fleet" no longer creates the scenario directly either —
//    * it advances to mission configuration. The scenario (with fleet
//    * AND every configured mission) is only actually created when
//    * MissionConfigurator's "Start" is clicked. */
//   const handleConnectFleetAdvance = () => {
//     setStage("configure-missions");
//   };

//   const handleBackToFleetConfig = () => {
//     setStage("configure-fleet");
//   };

//   const handleMissionPositionClick = (cell: { x: number; y: number }) => {
//     setPendingMissionPosition(cell);
//   };

//   const handleAddMission = (mission: MissionCreate) => {
//     setConfiguredMissions((prev: MissionCreate[]) => [...prev, mission]);
//     setPendingMissionPosition(null);
//   };

//   const handleUpdateMission = (id: string, updated: MissionCreate) => {
//     setConfiguredMissions((prev: MissionCreate[]) =>
//       prev.map((m: MissionCreate) => (m.id === id ? updated : m)),
//     );
//     setPendingMissionPosition(null);
//   };

//   const handleRemoveMission = (id: string) => {
//     setConfiguredMissions((prev: MissionCreate[]) =>
//       prev.filter((m: MissionCreate) => m.id !== id),
//     );
//   };

//   const handleStart = async () => {
//     if (!draftArea) return;
//     setStarting(true);
//     try {
//       await createAreaAndStart(
//         draftArea,
//         WORLD_WIDTH,
//         WORLD_HEIGHT,
//         configuredDrones,
//         configuredMissions,
//       );
//     } finally {
//       setStarting(false);
//     }
//   };

//   const handleSelectAgent = (id: string) => {
//     selectAgent(id);
//   };

//   const handleSelectMission = (id: string) => {
//     selectMission(id);
//   };

//   const handleReset = () => {
//     reset();
//     handleClearArea();
//     setStage("select-area");
//     setConfiguredDrones([]);
//     setPendingDronePosition(null);
//     setConfiguredMissions([]);
//     setPendingMissionPosition(null);
//   };

//   const selectedAgent = useMemo(() => {
//     if (selection.kind !== "agent" || !state) return null;
//     return state.agents.find((a: AgentOut) => a.id === selection.id) ?? null;
//   }, [selection, state]);

//   const selectedMission = useMemo(() => {
//     if (selection.kind !== "mission" || !state) return null;
//     return (
//       state.missions.find((m: MissionOut) => m.id === selection.id) ?? null
//     );
//   }, [selection, state]);

//   const geoBounds: GeoBounds | null = state?.geo_bounds ?? null;
//   const worldWidth = state?.world.width ?? null;
//   const worldHeight = state?.world.height ?? null;

//   const mapMode = hasSession
//     ? "place-mission" // inert once a session exists — no handlers are passed (see below), so clicks do nothing.
//     : stage === "configure-fleet"
//       ? "place-drone"
//       : stage === "configure-missions"
//         ? "place-mission"
//         : "select-area";

//   return (
//     <div className="app">
//       <Header
//         phase={state?.phase ?? null}
//         tick={state?.tick ?? null}
//         connected={hasSession}
//       />

//       <div className="app__body">
//         <main className="app__map-area">
//           {error && <ErrorBanner message={error} onDismiss={dismissError} />}

//           <GeoMap
//             bounds={geoBounds}
//             worldWidth={worldWidth}
//             worldHeight={worldHeight}
//             agents={state?.agents ?? []}
//             missions={state?.missions ?? []}
//             routes={routes}
//             selectedAgentId={selection.kind === "agent" ? selection.id : null}
//             selectedMissionId={
//               selection.kind === "mission" ? selection.id : null
//             }
//             onSelectAgent={handleSelectAgent}
//             onSelectMission={handleSelectMission}
//             mode={mapMode}
//             onAreaCornerClick={
//               !hasSession && stage === "select-area"
//                 ? handleAreaCornerClick
//                 : undefined
//             }
//             onMapClick={
//               !hasSession && stage === "configure-fleet"
//                 ? handleDronePositionClick
//                 : !hasSession && stage === "configure-missions"
//                   ? handleMissionPositionClick
//                   : undefined
//             }
//             draftArea={!hasSession ? draftArea : null}
//             draftWorldWidth={WORLD_WIDTH}
//             draftWorldHeight={WORLD_HEIGHT}
//             draftTargetCell={null}
//             draftDrones={!hasSession ? configuredDrones : undefined}
//             draftMissions={
//               !hasSession
//                 ? configuredMissions
//                     .filter((m: MissionCreate) => m.target_cells.length > 0)
//                     .map((m: MissionCreate) => ({
//                       id: m.id,
//                       name: m.name,
//                       x: m.target_cells[0][0],
//                       y: m.target_cells[0][1],
//                     }))
//                 : undefined
//             }
//           />

//           {hasSession && <MapLegend />}

//           {!hasSession && stage === "configure-fleet" && !pendingDronePosition && (
//             <div className="app__map-hint">
//               Click the map to set the next drone's starting position
//             </div>
//           )}

//           {!hasSession &&
//             stage === "configure-missions" &&
//             !pendingMissionPosition && (
//               <div className="app__map-hint">
//                 Click the map to set the next mission's target
//               </div>
//             )}
//         </main>

//         <aside className="app__side-rail">
//           {!hasSession && stage === "select-area" && (
//             <OperatingAreaSelector
//               firstCorner={firstCorner}
//               draftArea={draftArea}
//               onConfirm={handleConfirmArea}
//               onClear={handleClearArea}
//             />
//           )}

//           {!hasSession && stage === "configure-fleet" && (
//             <FleetConfigurator
//               drones={configuredDrones}
//               pendingPosition={pendingDronePosition}
//               connecting={false}
//               onAddDrone={handleAddDrone}
//               onRemoveDrone={handleRemoveDrone}
//               onConnectFleet={handleConnectFleetAdvance}
//               onCancel={handleBackToAreaSelection}
//             />
//           )}

//           {!hasSession && stage === "configure-missions" && (
//             <MissionConfigurator
//               missions={configuredMissions}
//               pendingPosition={pendingMissionPosition}
//               submitting={starting || creating || pendingAction === "start"}
//               onAddMission={handleAddMission}
//               onUpdateMission={handleUpdateMission}
//               onRemoveMission={handleRemoveMission}
//               onBack={handleBackToFleetConfig}
//               onStart={handleStart}
//             />
//           )}

//           {hasSession && (
//             <>
//               <OperationsPanel
//                 agentSummary={metrics?.agent_summary ?? null}
//                 missionSummary={metrics?.mission_summary ?? null}
//               />

//               {selectedAgent && (
//                 <AgentDetailPanel agent={selectedAgent} onClose={clear} />
//               )}
//               {selectedMission && (
//                 <MissionDetailPanel mission={selectedMission} onClose={clear} />
//               )}
//             </>
//           )}
//         </aside>
//       </div>

//       <ControlBar
//         phase={state?.phase ?? null}
//         tick={state?.tick ?? null}
//         pendingAction={pendingAction}
//         isPlaying={isPlaying}
//         lastStepResult={lastStepResult}
//         onStep={step}
//         onRun={run}
//         onReset={handleReset}
//       />
//     </div>
//   );
// }



import { useMemo, useState } from "react";
import { AgentDetailPanel } from "./components/AgentDetailPanel";
import { ControlBar } from "./components/ControlBar";
import { ErrorBanner } from "./components/ErrorBanner";
import { FleetConfigurator } from "./components/FleetConfigurator";
import { GeoMap } from "./components/GeoMap";
import { Header } from "./components/Header";
import { MapLegend } from "./components/MapLegend";
import { MissionConfigurator } from "./components/MissionConfigurator";
import type { TargetMode } from "./components/MissionConfigurator";
import { clampSecondCorner } from "./components/MissionConfigurator";
import { MissionDetailPanel } from "./components/MissionDetailPanel";
import { OperatingAreaSelector } from "./components/OperatingAreaSelector";
import { OperationsPanel } from "./components/OperationsPanel";
import { useScenario } from "./hooks/useScenario";
import { useSelection } from "./hooks/useSelection";
import type { GeoBounds, LatLng } from "./geo/coordinates";
import type { AgentCreate, AgentOut, MissionCreate, MissionOut } from "./types/argus";
import "./App.css";

const WORLD_WIDTH = 40;
const WORLD_HEIGHT = 40;

type PreSessionStage = "select-area" | "configure-fleet" | "configure-missions";

function boundsFromTwoCorners(a: LatLng, b: LatLng): GeoBounds {
  return {
    south: Math.min(a.lat, b.lat),
    north: Math.max(a.lat, b.lat),
    west: Math.min(a.lng, b.lng),
    east: Math.max(a.lng, b.lng),
  };
}

export function App() {
  const {
    sessionId,
    state,
    metrics,
    routes,
    lastStepResult,
    creating,
    pendingAction,
    isPlaying,
    playbackSpeed,
    error,
    createAreaAndStart,
    step,
    run,
    reset,
    setPlaybackSpeed,
    dismissError,
  } = useScenario();

  const { selection, selectAgent, selectMission, clear } = useSelection();

  const [stage, setStage] = useState<PreSessionStage>("select-area");
  const [firstCorner, setFirstCorner] = useState<LatLng | null>(null);
  const [draftArea, setDraftArea] = useState<GeoBounds | null>(null);

  const [configuredDrones, setConfiguredDrones] = useState<AgentCreate[]>([]);
  const [pendingDronePosition, setPendingDronePosition] = useState<{
    x: number;
    y: number;
  } | null>(null);

  const [configuredMissions, setConfiguredMissions] = useState<MissionCreate[]>(
    [],
  );
  const [pendingMissionPosition, setPendingMissionPosition] = useState<{
    x: number;
    y: number;
  } | null>(null);
  // Area-watch target selection: a SEPARATE two-click corner flow from
  // the operating-area one (firstCorner/draftArea above) -- both are
  // two-click rectangle selections on the same map, at different
  // stages and for different purposes, so they must not share state.
  const [missionTargetMode, setMissionTargetMode] = useState<TargetMode>("point");
  const [missionAreaFirstCorner, setMissionAreaFirstCorner] = useState<{
    x: number;
    y: number;
  } | null>(null);
  const [missionAreaSecondCorner, setMissionAreaSecondCorner] = useState<{
    x: number;
    y: number;
  } | null>(null);

  const [starting, setStarting] = useState(false);

  const hasSession = sessionId !== null;

  const handleAreaCornerClick = (latLng: LatLng) => {
    if (!firstCorner) {
      setFirstCorner(latLng);
      return;
    }
    setDraftArea(boundsFromTwoCorners(firstCorner, latLng));
  };

  const handleClearArea = () => {
    setFirstCorner(null);
    setDraftArea(null);
  };

  const handleConfirmArea = () => {
    setStage("configure-fleet");
  };

  const handleDronePositionClick = (cell: { x: number; y: number }) => {
    setPendingDronePosition(cell);
  };

  const handleAddDrone = (drone: AgentCreate) => {
    setConfiguredDrones((prev: AgentCreate[]) => [...prev, drone]);
    setPendingDronePosition(null);
  };

  const handleRemoveDrone = (id: string) => {
    setConfiguredDrones((prev: AgentCreate[]) => prev.filter((d: AgentCreate) => d.id !== id));
  };

  const handleBackToAreaSelection = () => {
    setStage("select-area");
  };

  const handleConnectFleetAdvance = () => {
    setStage("configure-missions");
  };

  const handleBackToFleetConfig = () => {
    setStage("configure-fleet");
  };

  const clearPendingMissionArea = () => {
    setMissionAreaFirstCorner(null);
    setMissionAreaSecondCorner(null);
  };

  const handleMissionTargetModeChange = (mode: TargetMode) => {
    setMissionTargetMode(mode);
    setPendingMissionPosition(null);
    clearPendingMissionArea();
  };

  const handleMissionPositionClick = (cell: { x: number; y: number }) => {
    if (missionTargetMode === "point") {
      setPendingMissionPosition(cell);
      return;
    }
    if (!missionAreaFirstCorner) {
      setMissionAreaFirstCorner(cell);
      return;
    }
    setMissionAreaSecondCorner(clampSecondCorner(missionAreaFirstCorner, cell));
  };

  const handleAddMission = (mission: MissionCreate) => {
    setConfiguredMissions((prev: MissionCreate[]) => [...prev, mission]);
    setPendingMissionPosition(null);
    clearPendingMissionArea();
  };

  const handleUpdateMission = (id: string, updated: MissionCreate) => {
    setConfiguredMissions((prev: MissionCreate[]) =>
      prev.map((m: MissionCreate) => (m.id === id ? updated : m)),
    );
    setPendingMissionPosition(null);
    clearPendingMissionArea();
  };

  const handleRemoveMission = (id: string) => {
    setConfiguredMissions((prev: MissionCreate[]) =>
      prev.filter((m: MissionCreate) => m.id !== id),
    );
  };

  const handleStart = async () => {
    if (!draftArea) return;
    setStarting(true);
    try {
      await createAreaAndStart(
        draftArea,
        WORLD_WIDTH,
        WORLD_HEIGHT,
        configuredDrones,
        configuredMissions,
      );
    } finally {
      setStarting(false);
    }
  };

  const handleSelectAgent = (id: string) => {
    selectAgent(id);
  };

  const handleSelectMission = (id: string) => {
    selectMission(id);
  };

  const handleReset = () => {
    reset();
    handleClearArea();
    setStage("select-area");
    setConfiguredDrones([]);
    setPendingDronePosition(null);
    setConfiguredMissions([]);
    setPendingMissionPosition(null);
    setMissionTargetMode("point");
    clearPendingMissionArea();
  };

  const selectedAgent = useMemo(() => {
    if (selection.kind !== "agent" || !state) return null;
    return state.agents.find((a: AgentOut) => a.id === selection.id) ?? null;
  }, [selection, state]);

  const selectedMission = useMemo(() => {
    if (selection.kind !== "mission" || !state) return null;
    return (
      state.missions.find((m: MissionOut) => m.id === selection.id) ?? null
    );
  }, [selection, state]);

  const geoBounds: GeoBounds | null = state?.geo_bounds ?? null;
  const worldWidth = state?.world.width ?? null;
  const worldHeight = state?.world.height ?? null;

  const mapMode = hasSession
    ? "place-mission"
    : stage === "configure-fleet"
      ? "place-drone"
      : stage === "configure-missions"
        ? "place-mission"
        : "select-area";

  const pendingMissionAreaCorners: [
    { x: number; y: number },
    { x: number; y: number } | null,
  ] | null = missionAreaFirstCorner
    ? [missionAreaFirstCorner, missionAreaSecondCorner]
    : null;

  const draftPointMissions =
    !hasSession
      ? configuredMissions
          .filter((m: MissionCreate) => m.target_cells.length === 1)
          .map((m: MissionCreate) => ({
            id: m.id,
            name: m.name,
            x: m.target_cells[0][0],
            y: m.target_cells[0][1],
          }))
      : undefined;

  const draftAreaMissions =
    !hasSession
      ? configuredMissions
          .filter((m: MissionCreate) => m.target_cells.length > 1)
          .map((m: MissionCreate) => ({
            id: m.id,
            name: m.name,
            cells: m.target_cells,
          }))
      : undefined;

  return (
    <div className="app">
      <Header
        phase={state?.phase ?? null}
        tick={state?.tick ?? null}
        connected={hasSession}
      />

      <div className="app__body">
        <main className="app__map-area">
          {error && <ErrorBanner message={error} onDismiss={dismissError} />}

          <GeoMap
            bounds={geoBounds}
            worldWidth={worldWidth}
            worldHeight={worldHeight}
            agents={state?.agents ?? []}
            missions={state?.missions ?? []}
            routes={routes}
            selectedAgentId={selection.kind === "agent" ? selection.id : null}
            selectedMissionId={
              selection.kind === "mission" ? selection.id : null
            }
            onSelectAgent={handleSelectAgent}
            onSelectMission={handleSelectMission}
            mode={mapMode}
            onAreaCornerClick={
              mapMode === "select-area" ? handleAreaCornerClick : undefined
            }
            onMapClick={
              !hasSession && stage === "configure-fleet"
                ? handleDronePositionClick
                : !hasSession && stage === "configure-missions"
                  ? handleMissionPositionClick
                  : undefined
            }
            draftArea={!hasSession ? draftArea : null}
            draftWorldWidth={WORLD_WIDTH}
            draftWorldHeight={WORLD_HEIGHT}
            draftTargetCell={null}
            draftDrones={!hasSession ? configuredDrones : undefined}
            draftMissions={draftPointMissions}
            draftMissionAreas={draftAreaMissions}
            pendingMissionAreaCorners={
              !hasSession && stage === "configure-missions"
                ? pendingMissionAreaCorners
                : null
            }
          />

          {hasSession && <MapLegend />}

          {!hasSession && stage === "configure-fleet" && !pendingDronePosition && (
            <div className="app__map-hint">
              Click the map to set the next drone's starting position
            </div>
          )}

          {!hasSession &&
            stage === "configure-missions" &&
            missionTargetMode === "point" &&
            !pendingMissionPosition && (
              <div className="app__map-hint">
                Click the map to set the next mission's target
              </div>
            )}

          {!hasSession &&
            stage === "configure-missions" &&
            missionTargetMode === "area" &&
            !missionAreaSecondCorner && (
              <div className="app__map-hint">
                {missionAreaFirstCorner
                  ? "Click the opposite corner to complete the watch area"
                  : "Click one corner of the watch area"}
              </div>
            )}
        </main>

        <aside className="app__side-rail">
          {!hasSession && stage === "select-area" && (
            <OperatingAreaSelector
              firstCorner={firstCorner}
              draftArea={draftArea}
              onConfirm={handleConfirmArea}
              onClear={handleClearArea}
            />
          )}

          {!hasSession && stage === "configure-fleet" && (
            <FleetConfigurator
              drones={configuredDrones}
              pendingPosition={pendingDronePosition}
              connecting={false}
              onAddDrone={handleAddDrone}
              onRemoveDrone={handleRemoveDrone}
              onConnectFleet={handleConnectFleetAdvance}
              onCancel={handleBackToAreaSelection}
            />
          )}

          {!hasSession && stage === "configure-missions" && (
            <MissionConfigurator
              missions={configuredMissions}
              pendingPosition={pendingMissionPosition}
              pendingAreaCorners={pendingMissionAreaCorners}
              submitting={starting || creating || pendingAction === "start"}
              onAddMission={handleAddMission}
              onUpdateMission={handleUpdateMission}
              onRemoveMission={handleRemoveMission}
              onBack={handleBackToFleetConfig}
              onStart={handleStart}
              onTargetModeChange={handleMissionTargetModeChange}
              targetMode={missionTargetMode}
            />
          )}

          {hasSession && (
            <>
              <OperationsPanel
                agentSummary={metrics?.agent_summary ?? null}
                missionSummary={metrics?.mission_summary ?? null}
              />

              {selectedAgent && (
                <AgentDetailPanel
                  agent={selectedAgent}
                  onClose={clear}
                  route={routes.get(selectedAgent.id) ?? null}
                />
              )}
              {selectedMission && (
                <MissionDetailPanel mission={selectedMission} onClose={clear} />
              )}
            </>
          )}
        </aside>
      </div>

      <ControlBar
        phase={state?.phase ?? null}
        tick={state?.tick ?? null}
        pendingAction={pendingAction}
        isPlaying={isPlaying}
        lastStepResult={lastStepResult}
        playbackSpeed={playbackSpeed}
        onSetPlaybackSpeed={setPlaybackSpeed}
        onStep={step}
        onRun={run}
        onReset={handleReset}
      />
    </div>
  );
}
