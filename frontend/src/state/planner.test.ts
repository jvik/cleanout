import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../api/api.ts";
import type { Job, Plan, PlanRequest } from "../api/types.ts";
import { place, plan } from "../lib/testing.ts";
import { createPlanner } from "./planner.ts";

const REQUEST: PlanRequest = {
  items: [{ id: "t", seasons: null }],
  places: ["library", "downloads", "torrents", "arr"],
  include_shared: false,
  only_duplicates: false,
};
const JOB = { id: "j1" } as Job;

interface Asked {
  request: PlanRequest;
  signal: AbortSignal | undefined;
  answer: (plan: Plan) => void;
  fail: (error: Error) => void;
}

/** An API that answers when the test says so. */
function slowApi() {
  const asked: Asked[] = [];
  return {
    asked,
    plan: vi.fn(
      (request: PlanRequest, signal?: AbortSignal) =>
        new Promise<Plan>((answer, fail) => asked.push({ request, signal, answer, fail })),
    ),
    delete: vi.fn(async (_planId: string): Promise<Job> => JOB),
  };
}

const settle = () => vi.advanceTimersByTimeAsync(0);

beforeEach(() => {
  vi.useFakeTimers();
});
afterEach(() => {
  vi.useRealTimers();
});

describe("planning", () => {
  it("asks at once, and then once after several quick changes", async () => {
    const api = slowApi();
    const planner = createPlanner(api, REQUEST);
    expect(api.asked).toHaveLength(1);
    planner.change({ places: ["library"] });
    planner.change({ places: ["library", "arr"] });
    planner.change({ places: ["arr"] });
    expect(api.asked).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(250);
    expect(api.asked).toHaveLength(2);
    expect(api.asked[1]?.request.places).toEqual(["arr"]);
  });

  it("ignores an old answer that comes late", async () => {
    const api = slowApi();
    const planner = createPlanner(api, REQUEST);
    planner.change({ places: ["library"] });
    await vi.advanceTimersByTimeAsync(250);
    expect(api.asked[0]?.signal?.aborted).toBe(true);

    api.asked[1]?.answer(plan({}, { id: "new" }));
    await settle();
    api.asked[0]?.answer(plan({}, { id: "old" }));
    await settle();
    expect(planner.getState()).toMatchObject({ plan: { id: "new" }, current: true });
  });

  it("isn't current from the moment something changes, also before it has asked", async () => {
    const api = slowApi();
    const planner = createPlanner(api, REQUEST);
    api.asked[0]?.answer(plan());
    await settle();
    expect(planner.getState().current).toBe(true);
    planner.change({ include_shared: true });
    expect(planner.getState()).toMatchObject({ plan: { id: "p1" }, current: false });
    expect(await planner.confirm()).toBeNull();
    expect(api.delete).not.toHaveBeenCalled();
  });

  it("doesn't ask about nothing, and can't delete it either", async () => {
    const api = slowApi();
    const planner = createPlanner(api, REQUEST);
    api.asked[0]?.answer(plan());
    await settle();
    planner.change({ places: [] });
    await vi.advanceTimersByTimeAsync(1000);
    expect(api.asked).toHaveLength(1);
    expect(await planner.confirm()).toBeNull();
  });

  it("shows an error, but not the one from stopping a request itself", async () => {
    const api = slowApi();
    const planner = createPlanner(api, REQUEST);
    planner.change({ include_shared: true });
    api.asked[0]?.fail(new DOMException("Aborted", "AbortError"));
    await vi.advanceTimersByTimeAsync(250);
    expect(planner.getState().error).toBeNull();
    api.asked[1]?.fail(new ApiError("The share is away.", 503));
    await settle();
    expect(planner.getState()).toMatchObject({ error: "The share is away.", current: false });
    planner.retry();
    expect(api.asked).toHaveLength(3);
  });

  it("remembers the library from before only symlinks were taken from it", async () => {
    const api = slowApi();
    const planner = createPlanner(api, REQUEST);
    api.asked[0]?.answer(plan({ library: place({ bytes: 50e9 }) }));
    await settle();
    planner.change({ places: ["downloads"] });
    await vi.advanceTimersByTimeAsync(250);
    api.asked[1]?.answer(plan({ library: place({ forced: true, bytes: 0 }) }));
    await settle();
    expect(planner.getState().wholeLibrary?.bytes).toBe(50e9);
  });

  it("is silent after it is closed", async () => {
    const api = slowApi();
    const planner = createPlanner(api, REQUEST);
    const listener = vi.fn();
    planner.subscribe(listener);
    planner.dispose();
    api.asked[0]?.answer(plan());
    await settle();
    expect(listener).not.toHaveBeenCalled();
    expect(planner.getState().plan).toBeNull();
  });
});

describe("deleting", () => {
  async function ready() {
    const api = slowApi();
    const planner = createPlanner(api, REQUEST);
    api.asked[0]?.answer(plan());
    await settle();
    return { api, planner };
  }

  it("carries out the plan that is shown, and only once", async () => {
    const { api, planner } = await ready();
    const [first, second] = await Promise.all([planner.confirm(), planner.confirm()]);
    expect(first).toBe(JOB);
    expect(second).toBeNull();
    expect(api.delete).toHaveBeenCalledExactlyOnceWith("p1");
  });

  it("says why nothing was deleted, plans again by itself, and waits for a new yes", async () => {
    const { api, planner } = await ready();
    api.delete.mockRejectedValueOnce(new ApiError("Something has changed.", 409));
    expect(await planner.confirm()).toBeNull();
    expect(api.asked).toHaveLength(2);
    expect(planner.getState()).toMatchObject({ current: false, deleting: false, error: null, refused: "Something has changed.", before: { id: "p1" } });

    api.asked[1]?.answer(plan({}, { id: "p2" }));
    await settle();
    expect(api.delete).toHaveBeenCalledTimes(1);
    expect(planner.getState()).toMatchObject({ plan: { id: "p2" }, current: true, refused: "Something has changed." });
    expect(await planner.confirm()).toBe(JOB);
    expect(api.delete).toHaveBeenLastCalledWith("p2");
    expect(planner.getState().before).toBeNull();
  });

  it("forgets the old plan when there can't be a new one", async () => {
    const { api, planner } = await ready();
    api.delete.mockRejectedValueOnce(new ApiError("This plan has been used.", 409));
    await planner.confirm();
    expect(planner.getState().plan).not.toBeNull();
    api.asked[1]?.fail(new ApiError("The title isn't there any more.", 404));
    await settle();
    expect(planner.getState()).toMatchObject({ plan: null, error: "The title isn't there any more.", refused: "This plan has been used." });
  });

  it("waits as long as it takes, and nothing can be changed meanwhile", async () => {
    const { api, planner } = await ready();
    let start = (_job: Job) => {};
    api.delete.mockReturnValueOnce(new Promise((resolve) => (start = resolve)));
    const confirmed = planner.confirm();
    expect(planner.getState().deleting).toBe(true);
    planner.change({ places: ["library"] });
    await vi.advanceTimersByTimeAsync(300_000);
    expect(planner.getState()).toMatchObject({ deleting: true, error: null, request: REQUEST });
    expect(await planner.confirm()).toBeNull();
    expect(api.delete).toHaveBeenCalledOnce();
    expect(api.asked).toHaveLength(1);
    start(JOB);
    expect(await confirmed).toBe(JOB);
  });

  it("doesn't say that nothing happened when the answer is lost", async () => {
    const { api, planner } = await ready();
    api.delete.mockRejectedValueOnce(new ApiError("Cleanout doesn't answer.", 0));
    expect(await planner.confirm()).toBeNull();
    expect(planner.getState()).toMatchObject({ current: false, refused: null, error: expect.stringContaining("look in History") });
    expect(await planner.confirm()).toBeNull();
    expect(api.delete).toHaveBeenCalledOnce();
  });

  it("keeps the plan after any other error", async () => {
    const { api, planner } = await ready();
    api.delete.mockRejectedValueOnce(new ApiError("Deleting is turned off.", 403));
    expect(await planner.confirm()).toBeNull();
    expect(api.asked).toHaveLength(1);
    expect(planner.getState()).toMatchObject({ error: "Deleting is turned off.", current: true, deleting: false });
  });
});
