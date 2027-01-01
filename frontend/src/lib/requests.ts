import type { TitleRequest } from "../api/types.ts";
import { relativeDate } from "./format.ts";
import { seasonsPhrase } from "./words.ts";

/** Everyone who asked, each once, in the order of the requests. */
export function peopleIn(requests: TitleRequest[]): string[] {
  return [...new Set(requests.map((request) => request.by))];
}

/**
 * Nobody who asked has watched any of it. One who has, or whom we can't tell about, is enough to leave it
 * out, because this is used to find what can go.
 */
export function neverWatchedByThem(requests: TitleRequest[]): boolean {
  return requests.length > 0 && requests.every((request) => request.viewed === false);
}

/** Only requests that name the season. One for everything is shown on the series. */
export function requestsForSeason(requests: TitleRequest[], season: number | null): TitleRequest[] {
  return season === null ? [] : requests.filter((request) => request.seasons?.includes(season));
}

export function viewedText(request: TitleRequest): string {
  if (request.viewed === null) return "Not known if they have watched it";
  return request.viewed ? "Has watched it" : "Hasn't watched it";
}

/** "maren, 3 months ago, seasons 1 and 2. Hasn't watched it." */
export function requestText(request: TitleRequest, now: number): string {
  const parts = [request.by, request.at && relativeDate(request.at, now), request.seasons && seasonsPhrase(request.seasons)];
  return `${parts.filter(Boolean).join(", ")}. ${viewedText(request)}.`;
}
