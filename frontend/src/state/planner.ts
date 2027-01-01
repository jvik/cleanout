import type { Job, Plan, PlanPlace, PlanRequest } from "../api/types.ts";

export interface PlannerState {
  request: PlanRequest;
  plan: Plan | null; // The newest answer, also while a newer one is on its way
  current: boolean; // Whether `plan` answers `request`. Nothing may be deleted when it doesn't
  wholeLibrary: PlanPlace | null; // From the newest plan that wasn't only about symlinks there
  error: string | null;
  before: Plan | null; // The plan that was refused, to show what is different now
  refused: string | null; // Why nothing was deleted, when it was worked out again because of that
  deleting: boolean; // The server takes its time here: it reads everything again first
}

export interface Planner {
  getState(): PlannerState;
  subscribe(listener: () => void): () => void;
  change(patch: Partial<PlanRequest>): void;
  retry(): void;
  /** Starts the job, or returns null when the plan has to be looked at again or something failed. */
  confirm(): Promise<Job | null>;
  dispose(): void;
}

interface PlannerApi {
  plan(request: PlanRequest, signal?: AbortSignal): Promise<Plan>;
  delete(planId: string): Promise<Job>;
}

const DEBOUNCE_MS = 200;

const NOT_SURE = "It may have started deleting anyway, so look in History before you try again.";

/** Keeps the plan in the delete dialog in step with what is chosen there. */
export function createPlanner(api: PlannerApi, request: PlanRequest): Planner {
  let state: PlannerState = {
    request,
    plan: null,
    current: false,
    wholeLibrary: null,
    error: null,
    before: null,
    refused: null,
    deleting: false,
  };
  let timer: ReturnType<typeof setTimeout> | undefined;
  let running: AbortController | undefined;
  const listeners = new Set<() => void>();

  function set(patch: Partial<PlannerState>) {
    state = { ...state, ...patch };
    for (const listener of listeners) listener();
  }

  async function ask() {
    const controller = new AbortController();
    running = controller;
    try {
      const plan = await api.plan(state.request, controller.signal);
      // An answer that was already on its way when something changed is still delivered. Ignore it.
      if (running !== controller) return;
      const { library } = plan.places;
      set({ plan, current: true, error: null, wholeLibrary: library.forced ? state.wholeLibrary : library });
    } catch (error) {
      if (running !== controller) return;
      // What was refused is no longer true, for instance when another tab has deleted the title.
      set({ error: messageOf(error), plan: state.refused ? null : state.plan });
    }
  }

  function plan(delay: number) {
    clearTimeout(timer);
    running?.abort();
    running = undefined;
    set({ current: false, error: null });
    // Without a place there is nothing to work out, and the server would refuse it.
    if (state.request.places.length === 0) return;
    if (delay === 0) void ask();
    else timer = setTimeout(() => void ask(), delay);
  }

  plan(0);

  return {
    getState: () => state,
    subscribe(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    change(patch) {
      if (state.deleting) return;
      set({ request: { ...state.request, ...patch }, before: null, refused: null });
      plan(DEBOUNCE_MS);
    },
    retry: () => plan(0),
    async confirm() {
      if (!state.plan || !state.current || state.deleting) return null;
      set({ deleting: true, error: null, before: null, refused: null });
      try {
        return await api.delete(state.plan.id);
      } catch (error) {
        const status = (error as { status?: number }).status ?? 0;
        set({ deleting: false });
        if (status === 409) {
          // Something has changed, or a job in another tab has made the plan useless. Nothing was deleted.
          plan(0);
          set({ before: state.plan, refused: messageOf(error) });
        } else if (status === 0 || status > 500) {
          // The answer got lost, perhaps in the proxy, and not necessarily the question.
          set({ current: false, error: `${messageOf(error)} ${NOT_SURE}` });
        } else {
          set({ error: messageOf(error) });
        }
        return null;
      }
    },
    dispose() {
      clearTimeout(timer);
      running?.abort();
      running = undefined;
      listeners.clear();
    },
  };
}

function messageOf(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}
