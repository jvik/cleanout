import { expect, it } from "vitest";
import { landing } from "./useDrag.ts";

const boxes = [
  { start: 0, end: 100 },
  { start: 100, end: 200 },
  { start: 200, end: 300 },
];

it("marks the edge where it would land", () => {
  expect(landing(boxes, 0, 160)).toEqual({ to: 1, mark: 200 });
  expect(landing(boxes, 0, 290)).toEqual({ to: 2, mark: 300 });
  expect(landing(boxes, 2, 20)).toEqual({ to: 0, mark: 0 });
  expect(landing(boxes, 2, 120)).toEqual({ to: 1, mark: 100 });
});

it("has no mark when it would stay", () => {
  expect(landing(boxes, 0, 140)).toEqual({ to: 0, mark: null });
  expect(landing(boxes, 1, 150)).toEqual({ to: 1, mark: null });
  expect(landing(boxes, 2, 900)).toEqual({ to: 2, mark: null });
  expect(landing(boxes.slice(0, 1), 0, 900)).toEqual({ to: 0, mark: null });
});
