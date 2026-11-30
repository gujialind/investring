"use client";

import { useReducer } from "react";
import {
  filterDraftReducer,
  type FilterDraftAction,
  type FilterDraftState,
  type FilterPatch,
} from "@/lib/draftFilter";

// 默认值在重置时现算，确保跨午夜后日期区间仍按当前日期计算。
export function useDraftFilters<T extends object>(
  initial: T,
  createDefaults: () => T,
  validate?: (draft: T) => string | null | undefined,
) {
  const [state, dispatch] = useReducer(
    (current: FilterDraftState<T>, action: FilterDraftAction<T>) =>
      filterDraftReducer(current, action),
    { applied: initial, draft: initial, open: false },
  );
  const error = validate?.(state.draft) ?? null;
  const isValid = error === null;
  const apply = () => {
    if (!isValid) return false;
    dispatch({ type: "apply" });
    return true;
  };

  return {
    applied: state.applied,
    draft: state.draft,
    isOpen: state.open,
    error,
    isValid,
    setApplied: (patch: FilterPatch<T>) => dispatch({ type: "setApplied", patch }),
    setDraft: (patch: FilterPatch<T>) => dispatch({ type: "setDraft", patch }),
    openDraft: () => dispatch({ type: "open" }),
    discardDraft: () => dispatch({ type: "discard" }),
    resetDraft: () => dispatch({ type: "resetDraft", value: createDefaults() }),
    resetApplied: () => dispatch({ type: "resetApplied", value: createDefaults() }),
    apply,
  };
}
