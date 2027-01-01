import { type ReactNode, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import type { Job, Status, Title, TitlesResponse } from "./api/types.ts";
import { ColumnMenu } from "./components/ColumnMenu.tsx";
import { allColumns, fitColumns, layOut, NARROW, scrollsSideways } from "./components/columns.ts";
import { DeleteDialog } from "./components/DeleteDialog.tsx";
import { DetailPanel } from "./components/DetailPanel.tsx";
import { type Features, FilterBar } from "./components/Filters.tsx";
import { Header, type ViewTab } from "./components/Header.tsx";
import { History } from "./components/History.tsx";
import { Icon } from "./components/Icon.tsx";
import { JobDialog, jobHeadline } from "./components/JobDialog.tsx";
import { KeyboardHelp } from "./components/KeyboardHelp.tsx";
import { Notices } from "./components/Notices.tsx";
import { SpaceBar } from "./components/SpaceBar.tsx";
import { type ListHandle, TitleList } from "./components/TitleList.tsx";
import { type DeleteItem, type DeleteTarget, itemsNoun, selectedItems, someSeasons, wholeTitle } from "./lib/deleting.ts";
import { type Filters, isPresetOn, makeFilter, NO_FILTERS, PRESETS, togglePreset, totalSize } from "./lib/filter.ts";
import { bytes, count, plural } from "./lib/format.ts";
import { indexersOfTitles } from "./lib/indexers.ts";
import { peopleIn } from "./lib/requests.ts";
import {
  keepExisting,
  NOTHING_SELECTED,
  type Selection,
  selectRange,
  selectSeasonRange,
  setSeasons,
  setTitles,
  toggle,
  toggleAll,
  toggleSeason,
} from "./lib/selection.ts";
import { type Sort, sortTitles } from "./lib/sort.ts";
import { flatten, parentOf, type TreeRow } from "./lib/tree.ts";
import { KIND_VIEW, type PageState, VIEW_KIND } from "./lib/url.ts";
import { kindNoun } from "./lib/words.ts";
import { useColumnSettings, withMoved } from "./state/columnSettings.ts";
import { type ChangePage, usePage } from "./state/page.ts";
import { type Details, type ServerState, useDetails, useJob, useServer } from "./state/server.ts";

const LABELS = { films: "Films", series: "Series", other: "Other" } as const;
const NOTHING = { films: "No films", series: "No series", other: "Nothing else" } as const;
const PANEL_MIN_WIDTH = 1080; // Narrower windows show the details on top of the list

export function App() {
  const server = useServer();
  const { status, data } = server;
  const [page, change] = usePage();
  const now = useNow();
  const windowWidth = useWindowWidth();
  const [selection, setSelection] = useState<Selection>(NOTHING_SELECTED);
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(new Set());
  const [target, setTarget] = useState<DeleteTarget | null>(null);
  const [help, setHelp] = useState(false);
  const { job, lost, setJob } = useJob(server.refresh);
  const [jobShown, setJobShown] = useState(false);

  const byId = useMemo(() => new Map(data?.titles.map((title) => [title.id, title])), [data]);
  const wanted = useMemo(() => {
    const withSeasons = [...selection].filter(([, seasons]) => seasons !== null).map(([id]) => id);
    return [...new Set([page.open ?? "", ...expanded, ...withSeasons])].filter((id) => byId.has(id));
  }, [page.open, expanded, selection, byId]);
  const details = useDetails(wanted, data?.revision);

  const seasonsIn = useCallback(
    (id: string) => details.entries.get(id)?.detail?.seasons.map((season) => season.number),
    [details.entries],
  );
  useEffect(() => {
    if (data) setSelection((old) => keepExisting(old, (id) => byId.has(id), seasonsIn));
  }, [data, byId, seasonsIn]);

  // What was open can be deleted by now.
  useEffect(() => {
    if (data && page.open !== null && !byId.has(page.open)) change({ open: null }, "replace");
  }, [data, byId, page.open, change]);

  const open = page.open === null ? null : (byId.get(page.open) ?? null);
  const panelIsModal = windowWidth < PANEL_MIN_WIDTH;
  const tabs = useMemo(() => viewTabs(data, page.view), [data, page.view]);

  const openTitle = useCallback(
    (next: Title | string) => {
      const title = typeof next === "string" ? byId.get(next) : next;
      if (!title) return;
      const view = KIND_VIEW[title.kind];
      change(view === page.view ? { open: title.id } : { view, open: title.id, filters: NO_FILTERS });
    },
    [byId, change, page.view],
  );

  function started(next: Job) {
    setTarget(null);
    setJob(next);
    setJobShown(true);
  }

  useEffect(() => {
    const label = page.view === "history" ? "History" : LABELS[page.view];
    document.title = open ? `${open.name} - Cleanout` : `${label} - Cleanout`;
  }, [page.view, open]);

  return (
    <div className={`app ${open && !panelIsModal ? "has-panel" : ""}`}>
      <div className="page">
        <Header tabs={tabs} current={page.view} sort={page.sort} change={change} status={status} now={now} onScan={server.scan} />
        <Notices
          status={status}
          connection={server.connection}
          problem={server.problem}
          hasTitles={data !== null}
          now={now}
          onRetry={server.refresh}
        />
        <main>
          {page.view === "history" ? (
            <History now={now} revision={status?.revision} />
          ) : !status || !data ? (
            <NoData server={server} />
          ) : (
            <TitlesView
              key={page.view}
              view={page.view}
              data={data}
              status={status}
              page={page}
              change={change}
              now={now}
              byId={byId}
              selection={selection}
              setSelection={setSelection}
              expanded={expanded}
              setExpanded={setExpanded}
              details={details}
              onDelete={(items) => setTarget({ items })}
              onHelp={() => setHelp(true)}
              keysOff={target !== null || help || (job !== null && jobShown) || (open !== null && panelIsModal)}
              busy={job?.state === "running"}
            />
          )}
        </main>
      </div>
      {job && !jobShown && (
        <div className="job-line" role="status">
          <span>{jobHeadline(job)}</span>
          <button type="button" className="link" onClick={() => setJobShown(true)}>
            Show
          </button>
          {job.state !== "running" && (
            <button type="button" className="icon-button" aria-label="Dismiss" onClick={() => setJob(null)}>
              <Icon name="close" />
            </button>
          )}
        </div>
      )}
      {open && status && (
        <DetailPanel
          title={open}
          related={relatedTitles(open, data)}
          entry={details.entries.get(open.id)}
          onRetry={() => details.retry(open.id)}
          chosen={selection.get(open.id)}
          modal={panelIsModal}
          goal={status.seeding_goal}
          now={now}
          onSelect={() => setSelection(toggle(selection, open.id))}
          onSelectSeason={(season) => setSelection(toggleSeason(selection, open.id, season, seasonsIn(open.id) ?? []))}
          onDelete={(seasons) =>
            setTarget({ items: [seasons ? someSeasons(open, seasons, details.entries.get(open.id)?.detail) : wholeTitle(open)] })
          }
          onCleanUp={() => setTarget({ items: [wholeTitle(open)], onlyDuplicates: true })}
          onOpen={openTitle}
          onClose={() => change({ open: null })}
        />
      )}
      {target && status && (
        <DeleteDialog target={target} status={status} goal={status.seeding_goal} onClose={() => setTarget(null)} onStarted={started} />
      )}
      {job && jobShown && (
        <JobDialog
          job={job}
          lost={lost}
          onClose={() => {
            setJobShown(false);
            if (job.state !== "running") setJob(null);
          }}
        />
      )}
      {help && <KeyboardHelp onClose={() => setHelp(false)} />}
    </div>
  );
}

interface TitlesViewProps {
  view: keyof typeof VIEW_KIND;
  data: TitlesResponse;
  status: Status;
  page: PageState;
  change: ChangePage;
  now: number;
  byId: Map<string, Title>;
  selection: Selection;
  setSelection: (selection: Selection) => void;
  expanded: ReadonlySet<string>;
  setExpanded: (expanded: ReadonlySet<string>) => void;
  details: Details;
  onDelete: (items: DeleteItem[]) => void;
  onHelp: () => void;
  keysOff: boolean;
  busy: boolean;
}

function TitlesView(props: TitlesViewProps) {
  const { view, data, status, page, change, now, byId, selection, setSelection, onDelete, onHelp, keysOff, busy } = props;
  const { expanded, setExpanded, details } = props;
  const { filters, sort } = page;
  const kind = VIEW_KIND[view];

  const inView = useMemo(() => data.titles.filter((title) => title.kind === kind), [data, kind]);
  const features = useMemo(() => findFeatures(inView, data, status, kind), [inView, data, status, kind]);
  const byLocation = useMemo(() => inView.filter(makeFilter(filters, now, "locations")), [inView, filters, now]);
  const indexers = useMemo(
    () => (features.indexers ? indexersOfTitles(inView, inView.filter(makeFilter(filters, now, "indexer"))) : []),
    [features, inView, filters, now],
  );
  const shown = useMemo(() => sortTitles(byLocation.filter(makeFilter(filters, now)), sort), [byLocation, filters, now, sort]);
  const order = useMemo(() => shown.map((title) => title.id), [shown]);
  const rows = useMemo(() => flatten(shown, expanded, details.entries), [shown, expanded, details.entries]);

  const [{ width, closed }, measure] = useWidth();
  const columnSettings = useColumnSettings(view);
  const narrow = width > 0 && width < NARROW;
  const { choice, order: columnOrder, widths } = columnSettings;
  const columns = useMemo(() => {
    const all = allColumns({
      series: kind === "tv",
      library: features.libraries.length > 1,
      resolution: inView.some((title) => title.resolution !== null),
      watch: features.watch,
      torrents: features.torrents,
      indexer: features.indexers,
      requests: features.requesters.length > 0,
    });
    return all.sort((a, b) => columnOrder.indexOf(a.key) - columnOrder.indexOf(b.key)); // The name is in no order, so first
  }, [kind, features, inView, columnOrder]);
  const room = width || 1200;
  const fitted = useMemo(() => (narrow ? columns : layOut(columns, choice, widths, room, kind === "tv")), [columns, choice, widths, room, narrow, kind]);
  const automatic = useMemo(() => fitColumns(columns, closed || room, kind === "tv").map(({ key }) => key), [columns, closed, room, kind]);

  const list = useRef<ListHandle>(null);
  const search = useRef<HTMLInputElement>(null);
  const [activeKey, setActiveKey] = useState<string | null>(null); // Of the row with the focus
  const lastIndex = useRef(0);
  const anchor = useRef<TreeRow | null>(null);

  const setFilters = useCallback(
    (patch: Partial<Filters>, how?: "push" | "replace") => {
      change({ filters: { ...page.filters, ...patch } }, how);
      list.current?.scrollToTop();
    },
    [change, page.filters],
  );

  const setSort = (next: Sort) => {
    change({ sort: next });
    list.current?.scrollToTop();
  };

  // The rows only render again when something about them changes, so what they call must stay the same.
  const seasonsIn = (id: string) => details.entries.get(id)?.detail?.seasons.map((season) => season.number) ?? [];
  const latest = useRef({ selection, order, expanded, seasonsIn });
  latest.current = { selection, order, expanded, seasonsIn };
  const select = useCallback(
    (row: TreeRow, range: boolean) => {
      const { selection, order, seasonsIn } = latest.current;
      const { titleId: id, season } = row;
      // A range is among the titles, or among the seasons of one series.
      const from = range && anchor.current?.type === row.type ? anchor.current : null;
      if (row.type === "title") {
        setSelection(from ? selectRange(selection, order, from.titleId, id) : toggle(selection, id));
      } else if (row.type === "season" && season !== null) {
        const all = seasonsIn(id);
        setSelection(
          from?.titleId === id && from.season !== null
            ? selectSeasonRange(selection, id, all, from.season, season)
            : toggleSeason(selection, id, season, all),
        );
      } else return; // An episode can't be deleted by itself
      if (!from) anchor.current = row;
      setActiveKey(row.key);
    },
    [setSelection],
  );
  const openRow = useCallback((id: string) => change({ open: id }), [change]);
  const toggleRow = useCallback(
    (row: TreeRow) => {
      const next = new Set(latest.current.expanded);
      if (!next.delete(row.key)) next.add(row.key);
      setExpanded(next);
      // When it closes, the row with the focus may have been inside.
      setActiveKey(row.key);
    },
    [setExpanded],
  );

  const activeIndex = activeKey === null ? -1 : rows.findIndex((row) => row.key === activeKey);
  const active = rows[activeIndex];
  if (activeIndex !== -1) lastIndex.current = activeIndex;

  const retry = (id: string) => {
    // The message goes away, and would take the focus with it.
    list.current?.reveal(rows.findIndex((row) => row.key === id));
    details.retry(id);
  };

  const selected = selectedItems(
    selection,
    (id) => byId.get(id),
    (id) => details.entries.get(id)?.detail,
  );
  const hidden = selected.length - shown.filter((title) => selection.has(title.id)).length;

  function moveTo(index: number, selecting: boolean) {
    const row = rows[index];
    if (!row) return;
    if (selecting && active) {
      // Moving with Shift selects what it leaves and what it comes to.
      setSelection([active, row].reduce(withRow, selection));
      anchor.current = row;
    }
    setActiveKey(row.key);
    list.current?.reveal(index);
    // The open panel follows along, without a stop for every row in the back button.
    if (page.open !== null && page.open !== row.titleId) change({ open: row.titleId }, "replace");
  }

  function withRow(old: Selection, { type, titleId, season }: TreeRow): Selection {
    if (type === "title") return setTitles(old, [titleId], true);
    return type === "season" && season !== null ? setSeasons(old, titleId, [season], true, seasonsIn(titleId)) : old;
  }

  /** What the delete key is about when nothing is selected. An episode only goes with its season. */
  function currentItem(): DeleteItem | null {
    if (page.open !== null && active?.titleId !== page.open) {
      const title = byId.get(page.open);
      return title ? wholeTitle(title) : null;
    }
    if (active?.type === "title") return wholeTitle(active.title);
    if (active?.type !== "season" || active.season === null) return null;
    return someSeasons(active.title, [active.season], details.entries.get(active.titleId)?.detail);
  }

  function onKey(event: KeyboardEvent) {
    if (keysOff || event.defaultPrevented || event.ctrlKey || event.metaKey || event.altKey) return;
    const element = event.target as HTMLElement;
    if (element.matches("input:not([type=checkbox]), select, textarea")) {
      if (event.key === "Escape") element.blur();
      // From the search, down to the results.
      if (event.key === "ArrowDown" && element === search.current) {
        event.preventDefault();
        moveTo(0, false);
      }
      return;
    }
    // Space and Enter belong to the button that has the focus.
    const onRow = element === document.body || element.matches('[role="row"]');
    const inList = onRow || element.closest(".list") !== null;
    const step = (by: number) => {
      event.preventDefault();
      const from = activeIndex === -1 ? Math.min(lastIndex.current, rows.length) - (by > 0 ? 1 : 0) : activeIndex;
      let to = from + by;
      // It is replaced in a moment, and would take the focus with it.
      while (isLoading(rows[to])) to += by;
      moveTo(Math.min(Math.max(to, 0), rows.length - 1), event.shiftKey);
    };
    switch (event.key) {
      case "/":
        event.preventDefault();
        search.current?.focus();
        search.current?.select();
        break;
      case "?":
        onHelp();
        break;
      case "j":
      case "J":
        step(1);
        break;
      case "k":
      case "K":
        step(-1);
        break;
      case "ArrowDown":
        if (inList) step(1);
        break;
      case "ArrowUp":
        if (inList) step(-1);
        break;
      case "ArrowRight":
        if (!inList || !active) break;
        event.preventDefault();
        if (active.open === false) toggleRow(active);
        else if (active.open && !isLoading(rows[activeIndex + 1])) moveTo(activeIndex + 1, false);
        break;
      case "ArrowLeft":
        if (!inList || !active) break;
        event.preventDefault();
        if (active.open) toggleRow(active);
        else moveTo(parentOf(rows, activeIndex), false);
        break;
      case "Home":
      case "End":
        if (element.matches('[role="row"]')) {
          event.preventDefault();
          moveTo(event.key === "Home" ? 0 : rows.length - 1, false);
        }
        break;
      case "x":
      case " ":
        if (active && (event.key === "x" || onRow)) {
          event.preventDefault();
          select(active, false);
        }
        break;
      case "Enter":
        if (onRow && active) {
          event.preventDefault();
          if (active.type === "message") {
            if (active.state === "error") retry(active.titleId);
          } else if (page.open === active.titleId) document.getElementById("detail-name")?.focus();
          else change({ open: active.titleId });
        }
        break;
      case "d":
      case "Delete": {
        const current = currentItem();
        const items = selected.length > 0 ? selected : current ? [current] : [];
        if (items.length > 0 && !busy) {
          event.preventDefault();
          onDelete(items);
        }
        break;
      }
      case "Escape":
        if (page.open !== null) {
          change({ open: null });
          if (activeIndex !== -1) list.current?.reveal(activeIndex);
        } else if (selection.size > 0) setSelection(NOTHING_SELECTED);
        break;
    }
  }

  const keys = useRef(onKey);
  keys.current = onKey;
  const retryNow = useRef(retry);
  retryNow.current = retry;
  const retryRow = useCallback((id: string) => retryNow.current(id), []);
  useEffect(() => {
    const listener = (event: KeyboardEvent) => keys.current(event);
    window.addEventListener("keydown", listener);
    return () => window.removeEventListener("keydown", listener);
  }, []);

  const answers = useMemo(
    () =>
      PRESETS.map((preset) => {
        const matches = inView.filter(makeFilter({ ...NO_FILTERS, ...preset.patch }, now));
        return { preset, size: totalSize(matches), useful: matches.length > 0 && matches.length < inView.length };
      }),
    [inView, now],
  );
  const presets = answers
    .map((answer) => ({ ...answer, on: isPresetOn(answer.preset, filters) }))
    .filter(({ useful, on }) => useful || on);

  if (inView.length === 0) {
    return (
      <div className="empty">
        <h2>{NOTHING[view]}</h2>
        <p>Neither the libraries nor the downloads have any.</p>
      </div>
    );
  }

  return (
    <div className="titles" ref={measure}>
      <SpaceBar titles={byLocation} chosen={filters.locations} onChange={(locations) => setFilters({ locations })} />
      {presets.length > 0 && (
        <div className="presets" role="group" aria-label="Common questions">
          {presets.map(({ preset, size, on }) => (
            <button key={preset.label} type="button" aria-pressed={on} onClick={() => change({ filters: togglePreset(preset, filters) })}>
              {preset.label} <span className="quiet">{bytes(size)}</span>
            </button>
          ))}
        </div>
      )}
      <Toolbar>
        <FilterBar
          filters={filters}
          onChange={setFilters}
          features={features}
          indexers={indexers}
          noun={kindNoun(kind, shown.length)}
          size={totalSize(shown)}
          total={inView.length}
          searchRef={search}
          narrow={narrow}
          sort={sort}
          columns={columns}
          onSort={setSort}
        />
        {!narrow && (
          <ColumnMenu
            columns={columns}
            automatic={automatic}
            cramped={fitted.length < automatic.length}
            scrolls={scrollsSideways(fitted, room)}
            settings={columnSettings}
            sort={sort}
          />
        )}
      </Toolbar>
      <TitleList
        ref={list}
        label={LABELS[view]}
        isTree={kind === "tv"}
        titles={shown}
        rows={rows}
        columns={fitted}
        width={room}
        narrow={narrow}
        sort={sort}
        onSort={setSort}
        onColumnWidth={columnSettings.setWidth}
        onColumnMove={(key, to) => columnSettings.setOrder(withMoved(columnOrder, fitted.slice(1).map((column) => column.key), key, to))}
        selection={selection}
        activeKey={activeKey}
        openId={page.open}
        goal={status.seeding_goal}
        now={now}
        onSelect={select}
        onSelectAll={() => setSelection(toggleAll(selection, order))}
        onOpen={openRow}
        onToggle={toggleRow}
        onRetry={retryRow}
        onFocusRow={setActiveKey}
      />
      {shown.length === 0 && (
        <div className="empty">
          <h2>Nothing matches</h2>
          <p>
            None of the {kindNoun(kind, inView.length)} match these filters.{" "}
            <button type="button" className="link" onClick={() => setFilters(NO_FILTERS)}>
              Clear filters
            </button>
          </p>
        </div>
      )}
      {/* Some browsers would fix it to the bottom of .page, which is a container, and not of the window. */}
      {selected.length > 0 &&
        createPortal(
          <div className="selection-bar" role="region" aria-label="Selection">
            <p role="status">
              <strong>{itemsNoun(selected)}</strong> selected, <strong>{bytes(totalSize(selected))}</strong>
              {hidden > 0 && <span className="selection-hidden">{count(hidden)} of them not shown here</span>}
            </p>
            <button type="button" onClick={() => setSelection(NOTHING_SELECTED)}>
              Clear
            </button>
            <button type="button" className={status.allow_delete ? "danger" : ""} disabled={busy} onClick={() => onDelete(selected)}>
              {status.allow_delete ? "Delete…" : "What would deleting do?"}
            </button>
          </div>,
          document.body,
        )}
    </div>
  );
}

const isLoading = (row: TreeRow | undefined) => row?.type === "message" && row.state === "loading";

/** Tells the list how high it is, since the column headings stick below it. */
function Toolbar({ children }: { children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const element = ref.current;
    if (!element) return;
    const observer = new ResizeObserver(() => {
      document.documentElement.style.setProperty("--toolbar-height", `${element.offsetHeight}px`);
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  return (
    <div className="toolbar" ref={ref}>
      {children}
    </div>
  );
}

function NoData({ server }: { server: ServerState }) {
  const { status, connection } = server;
  if (!status) {
    return connection === "ok" ? <p className="empty quiet loading">Loading…</p> : null; // The notice says the rest
  }
  if (status.scan.finished_at !== null) return <p className="empty quiet loading">Loading the titles…</p>;
  if (status.scan.state === "scanning") {
    return (
      <div className="empty">
        <h2>Scanning for the first time</h2>
        <p>{plural(status.scan.files_seen, "file")} so far. This can take a few minutes over the network.</p>
      </div>
    );
  }
  return (
    <div className="empty">
      <h2>Nothing has been scanned yet</h2>
      <p>
        <button type="button" onClick={server.scan}>
          Scan now
        </button>
      </p>
    </div>
  );
}

/** A view without a library and without titles is left out, unless it is the one being shown. */
function viewTabs(data: TitlesResponse | null, current: PageState["view"]): ViewTab[] {
  const tabs: ViewTab[] = [];
  for (const view of ["films", "series", "other"] as const) {
    const kind = VIEW_KIND[view];
    const titles = data?.titles.filter((title) => title.kind === kind) ?? [];
    const useful = titles.length > 0 || data?.libraries.some((library) => library.kind === kind);
    if (data && !useful && view !== current) continue;
    tabs.push({ view, label: LABELS[view], amount: data ? titles.length : null, size: totalSize(titles) });
  }
  return [...tabs, { view: "history", label: "History", amount: null, size: 0 }];
}

/** A column or a filter is only there when something in this view could have a value for it. */
function findFeatures(titles: Title[], data: TitlesResponse, status: Status, kind: Title["kind"]): Features {
  const known = titles.some((title) => title.watch.state !== "unknown" && title.watch.state !== "not_in_plex");
  return {
    libraries: data.libraries.filter((library) => library.kind === kind),
    watch: known || (kind !== "other" && status.sources.plex.state !== "off"),
    torrents: status.sources.transmission.state !== "off",
    monitored: titles.some((title) => title.arr !== null),
    ended: titles.some((title) => title.arr?.ended != null),
    indexers: titles.some((title) => title.torrents.some((torrent) => torrent.indexer !== null)),
    requesters: status.sources.seerr.state === "off" ? [] : peopleIn(titles.flatMap((title) => title.requests)).sort((a, b) => a.localeCompare(b)),
  };
}

function relatedTitles(title: Title, data: TitlesResponse | null): Title[] {
  return data?.titles.filter((other) => other.id === title.related_id || other.related_id === title.id) ?? [];
}

/** Good enough for "3 months ago", and it keeps the filters from running every second. */
function useNow(): number {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 60_000);
    return () => clearInterval(timer);
  }, []);
  return now;
}

function useWindowWidth(): number {
  const [width, setWidth] = useState(window.innerWidth);
  useEffect(() => {
    const onResize = () => setWidth(window.innerWidth);
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);
  return width;
}

/** How wide the list is, and how wide it is when the details are closed. */
function useWidth(): [{ width: number; closed: number }, (element: HTMLElement | null) => void] {
  const [widths, setWidths] = useState({ width: 0, closed: 0 });
  const observer = useRef<ResizeObserver | null>(null);
  const measure = useCallback((element: HTMLElement | null) => {
    observer.current?.disconnect();
    if (!element) return;
    const update = () => {
      const page = element.closest(".page");
      const panel = page ? Number.parseFloat(getComputedStyle(page).marginRight) || 0 : 0;
      setWidths({ width: element.clientWidth, closed: element.clientWidth + Math.round(panel) });
    };
    update();
    observer.current = new ResizeObserver(update);
    observer.current.observe(element);
  }, []);
  return [widths, measure];
}
