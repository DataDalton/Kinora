// Everything a library list matches across all its pages, for bulk selection.
import { api } from "@/lib/api";
import { REPEATED_PARAMS } from "@/lib/genres";

export type ListParams = Record<string, string | number | boolean | string[]>;

export interface MatchingTag {
	id: number;
	name: string;
	color: string | null;
	// The matching items that carry the tag.
	ids: number[];
}

export interface MatchingItems {
	ids: number[];
	tags: MatchingTag[];
}

// Rows asked for per request when a list has no endpoint of its own for ids.
const MUSIC_PAGE_SIZE = 200;

// The matching ids of the movie, show and anime lists come from the server in one answer.
export async function loadMatchingItems(
	library: "movies" | "shows" | "anime",
	filters: ListParams,
): Promise<MatchingItems> {
	const response = await api.get(`/${library}/ids`, {
		params: filters,
		paramsSerializer: REPEATED_PARAMS,
	});
	return response.data;
}

interface MusicRow {
	id: number;
	tags?: { id: number; name: string; color: string | null }[];
}

// The music lists are read page by page with the same filters as the page on screen.
export async function loadMatchingMusic(
	view: "artists" | "albums" | "tracks",
	filters: ListParams,
): Promise<MatchingItems> {
	const ids = new Set<number>();
	const tags = new Map<number, MatchingTag>();
	for (let page = 1; ; page++) {
		const response = await api.get(`/music/${view}`, {
			params: { ...filters, page, limit: MUSIC_PAGE_SIZE },
			paramsSerializer: REPEATED_PARAMS,
		});
		const rows: MusicRow[] = response.data[view] ?? [];
		for (const row of rows) {
			ids.add(row.id);
			for (const { id, name, color } of row.tags ?? []) {
				const tag = tags.get(id) ?? { id, name, color, ids: [] };
				tag.ids.push(row.id);
				tags.set(id, tag);
			}
		}
		if (rows.length < MUSIC_PAGE_SIZE) break;
	}
	return {
		ids: [...ids],
		tags: [...tags.values()].sort((a, b) => a.name.localeCompare(b.name)),
	};
}
