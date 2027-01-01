// Which columns a view has, in what order and how wide. Each is stored by itself, so that changing one of them
// leaves the others to the defaults. Null, or no width, is the default.
import { useState } from "react";
import { SORT_KEYS, type SortKey } from "../lib/sort.ts";

/** The columns to show beside the name, or null for as many as there is room for. */
export type ColumnChoice = SortKey[] | null;
/** Only those that somebody has set. */
export type ColumnWidths = Partial<Record<SortKey, number>>;

const USUAL_ORDER = SORT_KEYS.filter((key) => key !== "name"); // The name is always first

// A browser can refuse to store anything. Then the settings last until the page is closed.
const thisVisit = new Map<string, string | null>();

function read(name: string, view: string): unknown {
  const key = `cleanout.${name}.${view}`;
  try {
    return JSON.parse((thisVisit.has(key) ? thisVisit.get(key) : localStorage.getItem(key)) ?? "null");
  } catch {
    return null;
  }
}

function write(name: string, view: string, value: unknown): void {
  const key = `cleanout.${name}.${view}`;
  const text = value === null ? null : JSON.stringify(value);
  thisVisit.set(key, text);
  try {
    if (text === null) localStorage.removeItem(key);
    else localStorage.setItem(key, text);
  } catch {
    // Blocked or full. thisVisit has it.
  }
}

// Anything could have been stored, such as a column that a later version has dropped.

export function readChoice(view: string): ColumnChoice {
  const value = read("columns", view);
  if (!Array.isArray(value)) return null;
  const known = USUAL_ORDER.filter((key) => value.includes(key));
  // An empty list is a choice: only the names. A list of nothing but nonsense isn't.
  return known.length === 0 && value.length > 0 ? null : known;
}

/**
 * Every column, in the order of this view. One that the stored order doesn't know, from a later version, gets its
 * place after the column that it usually follows.
 */
export function readOrder(view: string): SortKey[] {
  const value = read("column-order", view);
  const order = Array.isArray(value) ? [...new Set(value)].filter((key) => USUAL_ORDER.includes(key)) : [];
  USUAL_ORDER.forEach((key, index) => {
    if (order.includes(key)) return;
    const before = USUAL_ORDER.slice(0, index).findLast((other) => order.includes(other));
    order.splice(before ? order.indexOf(before) + 1 : 0, 0, key);
  });
  return order;
}

export function readWidths(view: string): ColumnWidths {
  const value = read("column-widths", view);
  if (typeof value !== "object" || value === null) return {};
  const stored = value as Record<string, unknown>;
  return Object.fromEntries(SORT_KEYS.flatMap((key) => (Number.isFinite(stored[key]) ? [[key, stored[key]]] : [])));
}

/** The first change starts from what automatic shows. Chosen columns that don't exist right now stay chosen. */
export function withColumn(choice: ColumnChoice, automatic: SortKey[], key: SortKey, on: boolean): SortKey[] {
  const before = choice ?? automatic;
  return USUAL_ORDER.filter((other) => (other === key ? on : before.includes(other)));
}

/** Moves a column to a place among those that are `listed`. The ones between them that aren't listed stay put. */
export function withMoved(order: SortKey[], listed: SortKey[], key: SortKey, to: number): SortKey[] {
  const others = listed.filter((other) => other !== key);
  const neighbour = to > listed.indexOf(key) ? others[to - 1] : others[to];
  if (!neighbour || to === listed.indexOf(key)) return order;
  const next = order.filter((other) => other !== key);
  next.splice(next.indexOf(neighbour) + (to > listed.indexOf(key) ? 1 : 0), 0, key);
  return next;
}

const isUsual = (order: SortKey[]) => order.every((key, index) => key === USUAL_ORDER[index]);

export interface ColumnSettings {
  choice: ColumnChoice;
  order: SortKey[];
  widths: ColumnWidths;
  /** Whether there is something to reset. */
  changed: boolean;
  setChoice: (choice: ColumnChoice) => void;
  setOrder: (order: SortKey[]) => void;
  setWidth: (key: SortKey, width: number) => void;
  reset: () => void;
}

/** The view must stay the same for as long as the component lives. */
export function useColumnSettings(view: string): ColumnSettings {
  const [choice, showChoice] = useState(() => readChoice(view));
  const [order, showOrder] = useState(() => readOrder(view));
  const [widths, showWidths] = useState(() => readWidths(view));

  const setChoice = (next: ColumnChoice) => {
    showChoice(next);
    write("columns", view, next);
  };
  const setOrder = (next: SortKey[]) => {
    showOrder(next);
    write("column-order", view, isUsual(next) ? null : next);
  };
  const setWidths = (next: ColumnWidths) => {
    showWidths(next);
    write("column-widths", view, Object.keys(next).length === 0 ? null : next);
  };
  return {
    choice,
    order,
    widths,
    changed: choice !== null || !isUsual(order) || Object.keys(widths).length > 0,
    setChoice,
    setOrder,
    setWidth: (key, width) => setWidths({ ...widths, [key]: width }),
    reset: () => {
      setChoice(null);
      setOrder(USUAL_ORDER);
      setWidths({});
    },
  };
}
