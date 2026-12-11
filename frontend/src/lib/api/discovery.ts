import api from "../api";
import type { PlaybackMediaType } from "./playback";
import type {
	DetailMediaType,
	RequestState,
	WatchCard,
	WatchRowPage,
} from "./watch";

export const DISCOVERY_QUERY_KEY = "watch-discovery";

export type VideoMediaType = "movie" | "show" | "anime";
export type SeriesMediaType = "show" | "anime";
export type PersonSource = "tmdb" | "anilist";

// Quote search

export interface QuoteResult {
	card: WatchCard;
	text: string;
	// The lines spoken just before and after, absent from servers before they were sent.
	before?: string | null;
	after?: string | null;
	language: string | null;
	startSeconds: number;
	endSeconds: number;
	// Seconds to start playing from, a little before the line.
	position: number;
	time: string;
}

export interface QuoteSearch {
	query: string;
	results: QuoteResult[];
	// False when no line held the words in the typed order and lines with every word came back.
	exact: boolean;
}

export async function searchQuotes(
	query: string,
	language?: string,
): Promise<QuoteSearch> {
	const response = await api.get("/watch/quotes", {
		params: language ? { q: query, language } : { q: query },
	});
	return response.data;
}

export async function getQuoteIndexStatus(): Promise<{
	tracks: number;
	lines: number;
}> {
	const response = await api.get("/watch/quotes/status");
	return response.data;
}

// The player address of a quote, starting at its position.
export function quotePlayTarget(result: QuoteResult): {
	mediaType: PlaybackMediaType;
	id: number;
	startSeconds: number;
} {
	return {
		mediaType: result.card.mediaType as PlaybackMediaType,
		id: result.card.id,
		startSeconds: Math.max(0, Math.floor(result.position)),
	};
}

// People

export interface PersonInfo {
	source: PersonSource;
	id: number;
	name: string;
	profilePath: string | null;
	biography: string | null;
	knownFor: string | null;
	birthday: string | null;
}

export interface FilmographyEntry {
	mediaType: DetailMediaType;
	externalId: number;
	title: string;
	year: number | null;
	posterPath: string | null;
	overview: string | null;
	role: string | null;
	libraryId: number | null;
	requestStatus: RequestState | null;
	requestable: boolean;
}

export interface PersonPage {
	person: PersonInfo;
	library: WatchCard[];
	filmography: FilmographyEntry[];
	providerReached: boolean;
}

export async function getPerson(
	source: PersonSource,
	id: number,
): Promise<PersonPage> {
	const response = await api.get(`/watch/people/${source}/${id}`);
	return response.data;
}

// The person page of a cast member or director of an item. Anime credits are AniList staff.
export function personHref(
	mediaType: string,
	personId: number | null | undefined,
): string | null {
	if (!personId) return null;
	const source: PersonSource = mediaType === "anime" ? "anilist" : "tmdb";
	return `/watch/people/${source}/${personId}`;
}

// Picker

// A picker type. Shows and anime together are "show,anime".
export type PickMediaType = VideoMediaType | "show,anime";

export interface PickFilters {
	mediaType?: PickMediaType | null;
	maxMinutes?: number | null;
	genre?: string | null;
	mood?: string | null;
	keywords?: string[];
	unseen?: boolean;
	minRating?: number | null;
	// Only titles in this collection.
	collection?: number | null;
	// A quick pick row id whose filter applies instead of the others.
	row?: string | null;
}

// What the picker was opened to pick within, such as a genre page or a collection.
export interface PickContext {
	scope: "genre" | "collection";
	value: string;
}

// The picker address for a genre or a collection. mediaType limits the types, such as "show,anime".
export function pickerContextHref(
	scope: PickContext["scope"],
	value: string,
	mediaType?: string | null,
): string {
	const params = new URLSearchParams({ scope, value });
	if (mediaType) params.set("mediaType", mediaType);
	return `/watch/picker?${params.toString()}`;
}

export interface PickerOptions {
	types: VideoMediaType[];
	genres: string[];
	moods: { key: string; label: string }[];
	keywords: string[];
}

// Query parameters of a filter. Keywords repeat the keyword parameter, empty values are left out.
export function pickerParams(filters: PickFilters): URLSearchParams {
	const params = new URLSearchParams();
	if (filters.row) {
		params.set("row", filters.row);
		return params;
	}
	if (filters.mediaType) params.set("mediaType", filters.mediaType);
	if (filters.maxMinutes)
		params.set("maxMinutes", String(filters.maxMinutes));
	if (filters.genre) params.set("genre", filters.genre);
	if (filters.mood) params.set("mood", filters.mood);
	for (const keyword of filters.keywords ?? []) {
		if (keyword.trim()) params.append("keyword", keyword.trim());
	}
	if (filters.unseen) params.set("unseen", "true");
	if (filters.minRating) params.set("minRating", String(filters.minRating));
	if (filters.collection)
		params.set("collection", String(filters.collection));
	return params;
}

export async function getPickerOptions(): Promise<PickerOptions> {
	const response = await api.get("/watch/picker/options");
	return response.data;
}

export async function getPicks(
	filters: PickFilters,
	offset = 0,
	limit = 30,
): Promise<WatchRowPage> {
	const params = pickerParams(filters);
	params.set("offset", String(offset));
	params.set("limit", String(limit));
	const response = await api.get("/watch/picker", { params });
	return response.data;
}

export async function shufflePicks(
	filters: PickFilters,
	count?: number,
): Promise<WatchCard[]> {
	const params = pickerParams(filters);
	if (count) params.set("count", String(count));
	const response = await api.get("/watch/picker/shuffle", { params });
	return response.data.items ?? [];
}

// Up Later

export interface LaterEntry {
	id: number;
	mediaType: DetailMediaType;
	mediaId: number | null;
	externalId: number | null;
	title: string;
	year: number | null;
	posterPath: string | null;
	addedAt: string | null;
	card: WatchCard | null;
	requestStatus: RequestState | null;
}

// A title for Up Later, by its library id or by its provider id with what to show until it arrives.
export interface LaterRef {
	mediaType: DetailMediaType;
	id?: number | null;
	externalId?: number | null;
	title?: string | null;
	year?: number | null;
	posterPath?: string | null;
}

function laterParams(ref: LaterRef): Record<string, string | number> {
	const params: Record<string, string | number> = {
		mediaType: ref.mediaType,
	};
	if (ref.id) params.id = ref.id;
	if (ref.externalId) params.externalId = ref.externalId;
	return params;
}

export async function getLater(): Promise<LaterEntry[]> {
	const response = await api.get("/watch/later");
	return response.data.entries ?? [];
}

export async function getLaterState(ref: LaterRef): Promise<boolean> {
	const response = await api.get("/watch/later/state", {
		params: laterParams(ref),
	});
	return Boolean(response.data.listed);
}

export async function addLater(
	ref: LaterRef,
): Promise<{ id: number; added: boolean }> {
	const body: Record<string, unknown> = { mediaType: ref.mediaType };
	if (ref.id) body.id = ref.id;
	if (ref.externalId) body.externalId = ref.externalId;
	if (ref.title) body.title = ref.title;
	if (ref.year) body.year = ref.year;
	if (ref.posterPath) body.posterPath = ref.posterPath;
	const response = await api.post("/watch/later", body);
	return response.data;
}

export async function removeLater(ref: LaterRef): Promise<void> {
	await api.delete("/watch/later", { params: laterParams(ref) });
}

export async function removeLaterEntry(entryId: number): Promise<void> {
	await api.delete(`/watch/later/${entryId}`);
}

// Catch-up plans

export interface CatchupPlan {
	seriesType: SeriesMediaType;
	seriesId: number;
	title: string;
	posterPath: string | null;
	backdropPath: string | null;
	premiere: { date: string; season: number; episode: number } | null;
	targetDate: string | null;
	daysLeft: number | null;
	episodesLeft: number;
	// Regular episodes aired so far. Absent from servers before it was sent.
	episodesAired?: number;
	missingFiles: number;
	perDay: number;
	dueToday: number;
	watchedToday: number;
	nextEpisodes: {
		mediaType: PlaybackMediaType;
		id: number;
		code: string;
		title?: string | null;
	}[];
	done: boolean;
	planned: boolean;
}

export async function getCatchupPlans(): Promise<CatchupPlan[]> {
	const response = await api.get("/watch/catchup");
	return response.data.plans ?? [];
}

export async function getCatchupPlan(
	seriesType: SeriesMediaType,
	seriesId: number,
): Promise<CatchupPlan> {
	const response = await api.get(`/watch/catchup/${seriesType}/${seriesId}`);
	return response.data;
}

export async function saveCatchupPlan(
	seriesType: SeriesMediaType,
	seriesId: number,
	targetDate?: string | null,
): Promise<CatchupPlan> {
	const response = await api.put(
		`/watch/catchup/${seriesType}/${seriesId}`,
		targetDate ? { targetDate } : {},
	);
	return response.data;
}

export async function removeCatchupPlan(
	seriesType: SeriesMediaType,
	seriesId: number,
): Promise<void> {
	await api.delete(`/watch/catchup/${seriesType}/${seriesId}`);
}

// Year in review

export interface ReviewTitle {
	mediaType: VideoMediaType;
	id: number;
	title: string;
	posterPath: string | null;
	hours: number;
	episodes?: number;
}

export interface YearReview {
	year: number;
	hoursWatched: number;
	hoursListened: number;
	moviesFinished: number;
	episodesFinished: number;
	songsPlayed: number;
	topShows: ReviewTitle[];
	topMovies: ReviewTitle[];
	topGenres: { name: string; hours: number; share: number }[];
	topSongs: {
		id: number;
		title: string;
		artist: string | null;
		albumId: number | null;
		coverUrl: string | null;
		plays: number;
	}[];
	topArtists: { name: string; plays: number }[];
	// Hours watched in each month, January first.
	months: number[];
	busiestMonth: number | null;
	// Video hours by the hour of day and by weekday, Monday first, that sessions started at.
	// Absent from summaries stored before they were counted.
	hoursByHour?: number[];
	hoursByWeekday?: number[];
	empty: boolean;
	profileId: number;
	profileName: string | null;
	shared: boolean;
	// True for a year that is over, whose summary is stored.
	final: boolean;
	years?: number[];
}

export async function getYearReview(year?: number): Promise<YearReview> {
	const response = await api.get("/watch/review", {
		params: year ? { year } : undefined,
	});
	return response.data;
}

export async function shareYearReview(
	year: number,
	shared: boolean,
): Promise<YearReview> {
	const response = await api.put(`/watch/review/${year}/share`, { shared });
	return response.data;
}

export async function getSharedReview(
	profileId: number,
	year: number,
): Promise<YearReview> {
	const response = await api.get(`/watch/review/shared/${profileId}/${year}`);
	return response.data;
}

export function sharedReviewPath(profileId: number, year: number): string {
	return `/watch/review/shared/${profileId}/${year}`;
}

// More Like This

export async function getSimilar(
	mediaType: VideoMediaType,
	id: number,
): Promise<WatchCard[]> {
	const response = await api.get(`/watch/similar/${mediaType}/${id}`);
	return response.data.items ?? [];
}

// The editable filters of a quick pick row id, such as quick:short or quick:unseen:Comedy.
export function filtersFromRow(rowId: string | null | undefined): PickFilters {
	if (rowId === "quick:short")
		return { mediaType: "movie", maxMinutes: 90, unseen: true };
	const unseenPrefix = "quick:unseen:";
	if (rowId?.startsWith(unseenPrefix)) {
		const genre = rowId.slice(unseenPrefix.length).trim();
		if (genre) return { genre, unseen: true };
	}
	return {};
}
