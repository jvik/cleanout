const UNITS = ["B", "KB", "MB", "GB", "TB", "PB"] as const;
const DECIMALS = [0, 0, 0, 1, 2, 2] as const;

const LOCALE = "en-GB";
const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

/** Decimal units, as disks are sold: 1 GB is 1000^3 bytes. */
export function bytesParts(bytes: number): { value: string; unit: string } {
  let value = Math.abs(bytes);
  let index = 0;
  // Round first: 999.96 GB would otherwise become "1000.0 GB".
  while (index < UNITS.length - 1 && Number(value.toFixed(DECIMALS[index])) >= 1000) {
    value /= 1000;
    index += 1;
  }
  return {
    value: (bytes < 0 ? "-" : "") + value.toFixed(DECIMALS[index]),
    unit: UNITS[index] ?? "B",
  };
}

export function bytes(value: number): string {
  const parts = bytesParts(value);
  return `${parts.value}\u00a0${parts.unit}`;
}

const numberFormat = new Intl.NumberFormat(LOCALE);

export function count(value: number): string {
  return numberFormat.format(value);
}

/** "1 film", "3 films", "3 series". */
export function plural(value: number, one: string, many = `${one}s`): string {
  return `${count(value)}\u00a0${value === 1 ? one : many}`;
}

/** Cut off, not rounded: 0.999 must not look as if a goal of 1 is met. */
export function ratio(value: number): string {
  if (value >= 100) return String(Math.floor(value));
  const decimals = value >= 10 ? 1 : 2;
  const factor = 10 ** decimals;
  // The small number makes up for 1.15 * 100 being 114.99999999999999.
  return (Math.floor(value * factor + 1e-9) / factor).toFixed(decimals);
}

const dateFormat = new Intl.DateTimeFormat(LOCALE, { day: "numeric", month: "long", year: "numeric" });
const dateTimeFormat = new Intl.DateTimeFormat(LOCALE, {
  day: "numeric",
  month: "long",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
});
const timeFormat = new Intl.DateTimeFormat(LOCALE, { hour: "2-digit", minute: "2-digit" });
const dayMonthFormat = new Intl.DateTimeFormat(LOCALE, { day: "numeric", month: "short" });

export function exactDate(iso: string): string {
  return dateFormat.format(new Date(iso));
}

export function exactTime(iso: string): string {
  return dateTimeFormat.format(new Date(iso));
}

function startOfDay(time: number): number {
  return new Date(time).setHours(0, 0, 0, 0);
}

/** "today", "yesterday", "5 days ago", "3 months ago". Counted in calendar days. */
export function relativeDate(iso: string, now: number): string {
  const time = new Date(iso).getTime();
  const days = Math.round((startOfDay(now) - startOfDay(time)) / DAY);
  if (days <= 0) return "today";
  if (days === 1) return "yesterday";
  if (days < 14) return `${days} days ago`;
  if (days < 62) return `${Math.floor(days / 7)} weeks ago`;
  const months = monthsBetween(time, now);
  if (months < 24) return `${months} months ago`;
  return `${Math.floor(months / 12)} years ago`;
}

function monthsBetween(from: number, to: number): number {
  const a = new Date(from);
  const b = new Date(to);
  const months = (b.getFullYear() - a.getFullYear()) * 12 + b.getMonth() - a.getMonth();
  return b.getDate() < a.getDate() ? months - 1 : months;
}

/** "just now", "12 minutes ago", "3 hours ago", and then days. */
export function relativeTime(iso: string, now: number): string {
  const age = now - new Date(iso).getTime();
  if (age < MINUTE) return "just now";
  if (age < HOUR) return `${plural(Math.floor(age / MINUTE), "minute")} ago`;
  if (age < DAY) return `${plural(Math.floor(age / HOUR), "hour")} ago`;
  return relativeDate(iso, now);
}

/** "14:20" today, otherwise with the day. */
export function clock(iso: string, now: number): string {
  const date = new Date(iso);
  const time = timeFormat.format(date);
  return startOfDay(date.getTime()) === startOfDay(now) ? time : `${dayMonthFormat.format(date)}, ${time}`;
}

export function duration(seconds: number): string {
  const days = Math.floor(seconds / 86_400);
  if (days >= 1) return plural(days, "day");
  const hours = Math.floor(seconds / 3600);
  if (hours >= 1) return plural(hours, "hour");
  return plural(Math.floor(seconds / 60), "minute");
}

/** "1", "1 and 2", "1, 2 and 5". */
export function listOf(items: (string | number)[]): string {
  if (items.length <= 1) return String(items[0] ?? "");
  return `${items.slice(0, -1).join(", ")} and ${items.at(-1)}`;
}
