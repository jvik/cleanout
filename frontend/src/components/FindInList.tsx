import { type KeyboardEvent, type RefObject, useEffect, useRef, useState } from "react";
import { count } from "../lib/format.ts";
import { Icon } from "./Icon.tsx";

/**
 * Goes from hit to hit in a long list. It doesn't filter: everything that goes must stay on the page, or
 * somebody could confirm more than is shown.
 */
export function FindInList({ list, content }: { list: RefObject<HTMLElement | null>; content: unknown }) {
  const [query, setQuery] = useState("");
  const [hits, setHits] = useState<{ at: number; total: number }>({ at: 0, total: 0 });
  const found = useRef<Element[]>([]);

  function show(at: number, total: number) {
    for (const element of list.current?.querySelectorAll("[data-found]") ?? []) element.removeAttribute("data-found");
    found.current[at]?.setAttribute("data-found", "");
    found.current[at]?.scrollIntoView({ block: "center" });
    setHits({ at, total });
  }

  // The page already has all the lines as text, with the folder on a line of its own.
  useEffect(() => {
    const wanted = query.trim().toLowerCase();
    const lines = wanted ? [...(list.current?.querySelectorAll(".goes-group .goes-line") ?? [])] : [];
    found.current = lines.filter((line) => line.textContent.toLowerCase().includes(wanted));
    show(0, found.current.length);
  }, [query, content]);

  const { at, total } = hits;
  const step = (by: number) => total > 0 && show((at + by + total) % total, total);

  function onKey(event: KeyboardEvent) {
    if (event.key === "Enter") {
      event.preventDefault();
      step(event.shiftKey ? -1 : 1);
    } else if (event.key === "Escape" && query) {
      event.preventDefault(); // Or the dialog would close
      setQuery("");
    }
  }

  return (
    <div className="goes-find" role="search">
      <input type="search" aria-label="Find in the list" placeholder="Find in the list" value={query} onChange={(event) => setQuery(event.target.value)} onKeyDown={onKey} />
      <span className="quiet" role="status">
        {query.trim() && (total > 0 ? `${count(at + 1)} of ${count(total)}` : "No hits")}
      </span>
      <button type="button" className="icon-button" aria-label="Previous hit" disabled={total === 0} onClick={() => step(-1)}>
        <Icon name="up" />
      </button>
      <button type="button" className="icon-button" aria-label="Next hit" disabled={total === 0} onClick={() => step(1)}>
        <Icon name="down" />
      </button>
    </div>
  );
}
