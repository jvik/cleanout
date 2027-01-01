import type { Job, Plan, PlanRequest, Status, TitleDetail, TitlesResponse } from "./types.ts";

export interface Api {
  status(): Promise<Status>;
  scan(): Promise<Status>;
  titles(): Promise<TitlesResponse>;
  title(id: string, signal?: AbortSignal): Promise<TitleDetail>;
  plan(request: PlanRequest, signal?: AbortSignal): Promise<Plan>;
  delete(planId: string): Promise<Job>;
  job(id: string): Promise<Job>;
  history(): Promise<{ jobs: Job[] }>;
}

export class ApiError extends Error {
  readonly status: number; // 0 when there was no answer

  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}
