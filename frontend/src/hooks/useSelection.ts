import { useCallback, useState } from "react";

export type SelectionKind = "agent" | "mission" | null;

interface Selection {
  kind: SelectionKind;
  id: string | null;
}

/**
 * Tracks which single agent or mission is selected on the map/panels.
 * Selecting an agent clears a mission selection and vice versa, so the
 * detail panels never show two conflicting subjects at once.
 */
export function useSelection() {
  const [selection, setSelection] = useState<Selection>({
    kind: null,
    id: null,
  });

  const selectAgent = useCallback((id: string) => {
    setSelection((prev: Selection) =>
      prev.kind === "agent" && prev.id === id
        ? { kind: null, id: null }
        : { kind: "agent", id },
    );
  }, []);

  const selectMission = useCallback((id: string) => {
    setSelection((prev: Selection) =>
      prev.kind === "mission" && prev.id === id
        ? { kind: null, id: null }
        : { kind: "mission", id },
    );
  }, []);

  const clear = useCallback(() => setSelection({ kind: null, id: null }), []);

  return { selection, selectAgent, selectMission, clear };
}
