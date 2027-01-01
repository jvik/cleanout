import type { Place, Plan, PlanRequest, Title, TitleDetail } from "../api/types.ts";
import { bytes, plural } from "./format.ts";
import type { Selection } from "./selection.ts";
import { arrName, nameWithYear, seasonsPhrase, seasonsText, titlesNoun } from "./words.ts";

export const ALL_PLACES: Place[] = ["library", "downloads", "torrents", "arr"];

/** A whole title, or some seasons of it. */
export interface DeleteItem {
  title: Title;
  seasons: number[] | null;
  size: number;
}

/** What the dialog was opened for. */
export interface DeleteTarget {
  items: DeleteItem[];
  onlyDuplicates?: boolean; // Only the extra folders, of titles that are in the library several times
}

export function wholeTitle(title: Title): DeleteItem {
  return { title, seasons: null, size: title.size };
}

export function someSeasons(title: Title, seasons: readonly number[], detail: TitleDetail | null | undefined): DeleteItem {
  const size = detail?.seasons.reduce((sum, season) => sum + (seasons.includes(season.number) ? season.size : 0), 0);
  return { title, seasons: [...seasons], size: size ?? 0 };
}

export function selectedItems(
  selection: Selection,
  titleOf: (id: string) => Title | undefined,
  detailOf: (id: string) => TitleDetail | null | undefined,
): DeleteItem[] {
  return [...selection].flatMap(([id, seasons]) => {
    const title = titleOf(id);
    if (!title) return [];
    return [seasons ? someSeasons(title, seasons, detailOf(id)) : wholeTitle(title)];
  });
}

export function planRequest(target: DeleteTarget): PlanRequest {
  const only_duplicates = target.onlyDuplicates ?? false;
  return {
    items: target.items.map(({ title, seasons }) => ({ id: title.id, seasons })),
    places: only_duplicates ? ["library"] : ALL_PLACES,
    include_shared: false,
    only_duplicates,
  };
}

/** "the extra folder", or "2 extra folders". */
export function extraFolders({ items }: DeleteTarget): string {
  const amount = items.reduce((sum, { title }) => sum + Math.max(title.folders.length - 1, 0), 0);
  return amount > 1 ? plural(amount, "extra folder") : "the extra folder";
}

/** The heading of the dialog. */
export function deleteHeading(target: DeleteTarget): string {
  return target.onlyDuplicates ? `Remove ${extraFolders(target)} of ${targetName(target)}` : `Delete ${targetName(target)}`;
}

/** "3 films", "2 seasons" or "1 series and 2 seasons". */
export function itemsNoun(items: DeleteItem[]): string {
  const whole = items.filter((item) => item.seasons === null).map((item) => item.title);
  const seasons = items.reduce((sum, item) => sum + (item.seasons?.length ?? 0), 0);
  return [whole.length > 0 && titlesNoun(whole), seasons > 0 && seasonsText(seasons)].filter(Boolean).join(" and ");
}

/** As above, or "season 2" when it is about one series. */
export function targetNoun({ items }: DeleteTarget): string {
  const seasons = items.length === 1 ? items[0]?.seasons : null;
  return seasons ? seasonsPhrase(seasons) : itemsNoun(items);
}

/** "A Film (2019)" or "A Series (seasons 1 and 3)", for a list. */
export function itemName({ title, seasons }: DeleteItem): string {
  return seasons ? `${title.name} (${seasonsPhrase(seasons)})` : nameWithYear(title);
}

export function targetName(target: DeleteTarget): string {
  const [first] = target.items;
  if (!first || target.items.length > 1) return targetNoun(target);
  return first.seasons ? `${seasonsPhrase(first.seasons)} of ${first.title.name}` : nameWithYear(first.title);
}

export function hasSeasons(target: DeleteTarget): boolean {
  return target.items.some((item) => item.seasons !== null);
}

/** The apps that have something to remove, for the label of that choice. */
export function arrLabel(target: DeleteTarget): string {
  return arrName(target.items.flatMap(({ title }) => (title.arr ? [title.arr.app] : []))) || "Radarr and Sonarr";
}

/** What the button will do, in so many words. */
export function deleteLabel(plan: Plan, target: DeleteTarget): string {
  const { library, downloads, torrents, arr } = plan.places;
  const isLeft = (place: Place) => staysIn(place, plan);
  const noun = targetNoun(target);
  // The sum next to it says what is freed, which is almost nothing and not the point
  if (target.onlyDuplicates) return `Remove ${extraFolders(target)}`;
  if (library.selected || downloads.selected) {
    let from = "";
    if (isLeft("library") && downloads.selected) from = " from the downloads";
    if (isLeft("downloads") && library.selected) from = " from the library";
    return `Delete ${noun}${from}, free ${plan.freed_bytes > 0 ? bytes(plan.freed_bytes) : "nothing"}`;
  }
  if (torrents.selected) return `Remove ${plural(torrents.count, "torrent")}, keep the files`;
  if (arr.selected) return hasSeasons(target) ? `Stop monitoring ${noun}` : `Remove ${noun} from ${arrLabel(target)}`;
  return "Delete";
}

export function togglePlace(places: Place[], place: Place): Place[] {
  return ALL_PLACES.filter((other) => (other === place ? !places.includes(place) : places.includes(other)));
}

/** The box of a place. The choice shows at once, and what the server makes of it when it answers. */
export function tickOf(place: Place, plan: Plan, places: Place[]): "on" | "some" | "off" {
  const { available, selected, forced } = plan.places[place];
  if (places.includes(place) && (available || selected)) return "on";
  if (!forced) return "off";
  return isPartly(place, plan) ? "some" : "on";
}

/**
 * Another choice takes something from here, but not everything. Of the library, only symlinks are ever
 * taken like that. Then the person can still choose all of it.
 */
export function isPartly(place: Place, plan: Plan): boolean {
  const { forced, count } = plan.places[place];
  return forced && (place === "library" || goingFrom(place, plan) < count);
}

/** How many of them go from here. `count` is how many there are. */
export function goingFrom(place: Place, plan: Plan): number {
  if (place === "torrents") return plan.torrents.length;
  if (place === "arr") return plan.arr.length;
  return plan.files.filter((file) => file.place === place).length;
}

/** Chosen, but impossible now, such as when Transmission is down. They block the plan until they are left out. */
export function stuckPlaces(plan: Plan): Place[] {
  return ALL_PLACES.filter((place) => plan.places[place].selected && !plan.places[place].available);
}

/** What removing the torrents means for the files. A torrent can seed from the library too, not only from a download. */
export function torrentsNote({ places: { library, downloads } }: Plan): string | null {
  if (downloads.selected) return null;
  if (!library.selected) return "Stops the seeding. The files stay.";
  return downloads.count > 0 ? "Stops the seeding. The downloads stay." : null;
}

/** Something stays there, because it isn't chosen or because it can't be deleted now. */
function staysIn(place: Place, plan: Plan): boolean {
  const { selected, available, count } = plan.places[place];
  return isPartly(place, plan) || (!selected && (available || count > 0));
}

export function isEverywhere(plan: Plan): boolean {
  return !ALL_PLACES.some((place) => staysIn(place, plan));
}
