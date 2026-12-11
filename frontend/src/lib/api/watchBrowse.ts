import api from "../api";
import { normalizeCards, type WatchCard } from "./watch";

// The browse pages of Watch mode: every movie, every show and anime, every album and every
// artist the active profile may see, sorted and filtered.

export type BrowseSection = "movies" | "shows" | "albums";
export type BrowseSort = "added" | "title" | "year" | "yearDesc" | "rating";
export type ArtistSort = "name" | "added";
export type WatchState = "unwatched" | "inProgress" | "watched";
export type RuntimeBand = "short" | "standard" | "long";
export type SeriesStatus = "continuing" | "ended";
export type SeriesKind = "show" | "anime";
export type PictureFilter = "4k" | "hdr" | "dv";

export interface BrowseFilters {
	genres: string[];
	// Music only.
	decade: number | null;
	watch: WatchState | null;
	// The lowest rating on the 0 to 10 scale.
	minRating: number | null;
	// Movies only.
	runtime: RuntimeBand | null;
	// The highest age an item may be rated for.
	maxAge: number | null;
	// Shows only.
	status: SeriesStatus | null;
	kind: SeriesKind | null;
	picture: PictureFilter | null;
}

export const EMPTY_FILTERS: BrowseFilters = {
	genres: [],
	decade: null,
	watch: null,
	minRating: null,
	runtime: null,
	maxAge: null,
	status: null,
	kind: null,
	picture: null,
};

type FilterKey = Exclude<keyof BrowseFilters, "genres">;

// The filters each section offers. A stored value of a filter the section lacks is never sent.
export const SECTION_FILTERS: Record<BrowseSection, FilterKey[]> = {
	movies: ["watch", "minRating", "runtime", "maxAge", "picture"],
	shows: ["watch", "minRating", "maxAge", "status", "kind", "picture"],
	albums: ["decade"],
};

// The filters of the section that hold a value, genres included.
export function activeFilters(
	section: BrowseSection,
	filters: BrowseFilters,
): Partial<BrowseFilters> {
	const active: Partial<BrowseFilters> = {};
	if (filters.genres.length > 0) active.genres = filters.genres;
	for (const key of SECTION_FILTERS[section]) {
		const value = filters[key];
		if (value !== null && value !== undefined)
			(active as Record<string, unknown>)[key] = value;
	}
	return active;
}

export interface BrowsePage {
	items: WatchCard[];
	more: boolean;
	// How many items match, on the first page only.
	total: number | null;
	// The artist the albums are filtered to, on the first page only.
	artistName: string | null;
}

export interface BrowseGenre {
	name: string;
	count: number;
}

export interface BrowseAgeRating {
	age: number;
	// The certification most items of this age carry in the release region, such as PG-13.
	label: string | null;
	count: number;
}

export interface BrowseOptions {
	genres: BrowseGenre[];
	decades: number[];
	ageRatings: BrowseAgeRating[];
}

// Counts for the banner of a section. Movies and shows fill total, unwatched, inProgress and
// continuing, shows add shows and anime, and music fills albums, artists and tracks.
export type BrowseStats = Partial<
	Record<
		| "total"
		| "unwatched"
		| "inProgress"
		| "continuing"
		| "shows"
		| "anime"
		| "albums"
		| "artists"
		| "tracks",
		number
	>
>;

export interface BrowseSummary {
	stats: BrowseStats;
	// TMDB backdrop paths or AniList banner URLs, or album cover URLs for music.
	images: string[];
}

export interface BrowseArtist {
	id: number;
	name: string;
	imageUrl: string | null;
	albumCount: number;
}

export interface ArtistPage {
	items: BrowseArtist[];
	more: boolean;
	total: number | null;
}

export const BROWSE_QUERY_KEY = "watch-browse";
export const BROWSE_PAGE_SIZE = 60;

// Query parameters with repeated genre keys, the form the server reads lists in.
function browseParams(
	values: Record<string, string | number | boolean | null | undefined>,
	genres: string[],
): URLSearchParams {
	const params = new URLSearchParams();
	for (const [key, value] of Object.entries(values)) {
		if (value === null || value === undefined || value === false) continue;
		params.append(key, String(value));
	}
	for (const genre of genres) params.append("genre", genre);
	return params;
}

function totalOf(value: unknown): number | null {
	return typeof value === "number" ? value : null;
}

export async function getBrowsePage(
	section: BrowseSection,
	sort: BrowseSort,
	filters: BrowseFilters,
	offset: number,
	artistId: number | null = null,
	limit: number = BROWSE_PAGE_SIZE,
	// One keyword from a detail page's keyword chips, kept apart from the stored filters.
	keyword: string | null = null,
): Promise<BrowsePage> {
	const { genres = [], ...chosen } = activeFilters(section, filters);
	const params = browseParams(
		{
			sort,
			...chosen,
			artist: artistId,
			keyword,
			offset,
			limit,
		},
		genres,
	);
	const data = (await api.get(`/watch/browse/${section}`, { params })).data;
	return {
		items: normalizeCards(data?.items),
		more: Boolean(data?.more),
		total: totalOf(data?.total),
		artistName:
			typeof data?.artistName === "string" ? data.artistName : null,
	};
}

export async function getBrowseOptions(
	section: BrowseSection,
): Promise<BrowseOptions> {
	const data = (await api.get(`/watch/browse/${section}/options`)).data;
	return {
		genres: Array.isArray(data?.genres) ? data.genres : [],
		decades: Array.isArray(data?.decades) ? data.decades : [],
		ageRatings: Array.isArray(data?.ageRatings) ? data.ageRatings : [],
	};
}

export async function getBrowseSummary(
	section: BrowseSection,
): Promise<BrowseSummary> {
	const data = (await api.get(`/watch/browse/${section}/summary`)).data;
	const stats: BrowseStats = {};
	if (data?.stats && typeof data.stats === "object") {
		for (const [key, value] of Object.entries(data.stats)) {
			if (typeof value === "number")
				stats[key as keyof BrowseStats] = value;
		}
	}
	return {
		stats,
		images: Array.isArray(data?.images)
			? data.images.filter(
					(image: unknown): image is string =>
						typeof image === "string" && image.length > 0,
				)
			: [],
	};
}

export async function getBrowseArtists(
	sort: ArtistSort,
	genres: string[],
	offset: number,
	limit: number = BROWSE_PAGE_SIZE,
): Promise<ArtistPage> {
	const params = browseParams({ sort, offset, limit }, genres);
	const data = (await api.get("/watch/browse/artists", { params })).data;
	return {
		items: Array.isArray(data?.items) ? data.items : [],
		more: Boolean(data?.more),
		total: totalOf(data?.total),
	};
}
