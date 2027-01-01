import { type Api, ApiError } from "./api.ts";

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  let response: Response;
  try {
    // The login in front of the app answers with a redirect to its own page when you are signed out.
    response = await fetch(path, { ...init, redirect: "manual" });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new ApiError("Cleanout doesn't answer.", 0);
  }
  if (response.type === "opaqueredirect") throw new ApiError("You have been signed out.", 401);
  const body: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const message = (body as { error?: unknown } | null)?.error;
    throw new ApiError(typeof message === "string" ? message : `The server answered ${response.status}.`, response.status);
  }
  if (body === null) throw new ApiError("The server answered with something unexpected.", response.status);
  return body as T;
}

function post<T>(path: string, body: unknown, signal?: AbortSignal): Promise<T> {
  return request<T>(path, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Cleanout": "1" },
    body: JSON.stringify(body),
    signal: signal ?? null,
  });
}

const server: Api = {
  status: () => request("/api/status"),
  scan: () => post("/api/scan", {}),
  titles: () => request("/api/titles"),
  title: (id, signal) => request(`/api/titles/${encodeURIComponent(id)}`, { signal: signal ?? null }),
  plan: (body, signal) => post("/api/plan", body, signal),
  delete: (planId) => post("/api/delete", { plan_id: planId }),
  job: (id) => request(`/api/jobs/${encodeURIComponent(id)}`),
  history: () => request("/api/history"),
};

// DEV comes first, so that the build drops the imitation completely.
export const api: Api =
  import.meta.env.DEV && import.meta.env.VITE_MOCK ? (await import("../mock/server.ts")).startMock() : server;
