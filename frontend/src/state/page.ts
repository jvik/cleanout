import { useCallback, useMemo, useSyncExternalStore } from "react";
import { formatPage, type PageState, parsePage } from "../lib/url.ts";

const listeners = new Set<() => void>();

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  window.addEventListener("popstate", listener);
  return () => {
    listeners.delete(listener);
    window.removeEventListener("popstate", listener);
  };
}

export type ChangePage = (patch: Partial<PageState>, how?: "push" | "replace") => void;

/** The address is the state. `replace` is for small steps that the back button shouldn't stop at. */
export function usePage(): [PageState, ChangePage] {
  const search = useSyncExternalStore(subscribe, () => window.location.search);
  const page = useMemo(() => parsePage(search), [search]);

  const change = useCallback<ChangePage>((patch, how = "push") => {
    const next = formatPage({ ...parsePage(window.location.search), ...patch });
    if (next === window.location.search) return;
    const url = window.location.pathname + next + window.location.hash;
    if (how === "push") window.history.pushState(null, "", url);
    else window.history.replaceState(null, "", url);
    for (const listener of listeners) listener();
  }, []);

  return [page, change];
}
