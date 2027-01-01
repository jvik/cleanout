const PATHS = {
  search: "M7 12.5a5.5 5.5 0 1 1 0-11 5.5 5.5 0 0 1 0 11ZM11 11l3.5 3.5",
  close: "m3.5 3.5 9 9m0-9-9 9",
  check: "m2.5 8.5 3.5 3.5 7.5-8",
  clock: "M8 14A6 6 0 1 1 8 2a6 6 0 0 1 0 12ZM8 4.8V8l2.2 1.6",
  copy: "M5.5 5.5h8v8h-8zM10.5 5.5v-3h-8v8h3",
  refresh: "M13.5 6.5A6 6 0 1 0 14 9M13.8 2.5v4h-4",
  warning: "M8 2 14.5 13.5h-13L8 2ZM8 6.5v3.2M8 11.4v.4",
  info: "M8 14A6 6 0 1 1 8 2a6 6 0 0 1 0 12ZM8 7.4v3.4M8 5v.3",
  down: "M8 3v9.5M4 9l4 4 4-4",
  up: "M8 13V3.5M4 7l4-4 4 4",
  chevron: "m4 6 4 4 4-4",
  folder: "M1.5 13V3h4.3l1.5 2h7.2v8h-13Z",
  grip: "M3 5.5h10M3 10.5h10",
} as const;

export function Icon({ name, label }: { name: keyof typeof PATHS; label?: string }) {
  return (
    <svg
      className={`icon icon-${name}`}
      viewBox="0 0 16 16"
      width="16"
      height="16"
      role={label ? "img" : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
    >
      <path d={PATHS[name]} />
    </svg>
  );
}
