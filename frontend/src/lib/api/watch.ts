import axios from "axios";
import api from "../api";
import type {
	PlaybackMediaType,
	PlaybackVersion,
	WatchProgress,
} from "./playback";
import { normalizeSubtitleStyle, type SubtitleStyle } from "./subtitles";
import { boxColorOf, boxOpacityOf } from "../playback/subtitles/style";
import {
	normalizeEqPresets,
	normalizePlayerSettings,
	type EqPreset,
	type PlayerSettings,
	type PlayerSettingsPatch,
} from "./playerSettings";
import { DEFAULT_STILL_WATCHING_AFTER } from "../playback/markers";
import { resumePercent } from "../playback/resume";
import type { Bookmark, Clip } from "./playerExtras";

export type CardMediaType =
	| "movie"
	| "show"
	| "anime"
	| "episode"
	| "anime_episode"
	| "album"
	| "track";

// Items with their own Watch detail page.
export type DetailMediaType = "movie" | "show" | "anime" | "album";

export const DETAIL_MEDIA_TYPES: DetailMediaType[] = [
	"movie",
	"show",
	"anime",
	"album",
];

export interface CardProgress {
	position: number;
	duration: number;
	watched: boolean;
}

export interface WatchCard {
	mediaType: CardMediaType;
	id: number;
	title: string;
	subtitle: string | null;
	year: number | null;
	posterPath: string | null;
	backdropPath: string | null;
	stillPath: string | null;
	// A stream link of a frame of the episode's file, for an episode without a still.
	frameUrl?: string | null;
	progress: CardProgress | null;
	playable: boolean;
	badge: string | null;
	// Set for episodes, the series the episode belongs to.
	show?: { type: "show" | "anime"; id: number; title: string } | null;
}

export type RowKind =
	| "continue"
	| "nextup"
	| "coming"
	| "recent"
	| "collection"
	| "genre"
	| string;

export interface WatchRow {
	id: string;
	title: string;
	kind: RowKind;
	items: WatchCard[];
	more: boolean;
}

export interface WatchHome {
	rows: WatchRow[];
}

export interface WatchRowPage {
	items: WatchCard[];
	more: boolean;
}

export interface WatchPerson {
	id: number;
	name: string;
	character?: string | null;
	profilePath?: string | null;
}

export interface WatchEpisode {
	id: number;
	mediaType: "episode" | "anime_episode";
	seasonNumber: number;
	episodeNumber: number;
	title: string;
	overview: string | null;
	stillPath: string | null;
	// A stream link of a frame of the episode's file, for an episode without a still.
	frameUrl?: string | null;
	runtime: number | null;
	airDate: string | null;
	progress: CardProgress | null;
	playable: boolean;
	// The episode's versions when it has two or more files, else empty. Absent from older servers.
	versions?: PlaybackVersion[];
	// The extras about this episode, such as "Inside" featurettes. Absent from older servers.
	extras?: WatchExtra[];
}

export interface WatchSeason {
	seasonNumber: number;
	title: string | null;
	episodes: WatchEpisode[];
	// The extras in this season's folder, in display order. Absent from older servers.
	extras?: WatchExtra[];
}

export type ExtraKind =
	| "trailer"
	| "featurette"
	| "behindTheScenes"
	| "deletedScene"
	| "interview"
	| "scene"
	| "short"
	| "other";

// A featurette, trailer, deleted scene or other bonus video beside a movie or series. It plays as
// media type extra with its id.
export interface WatchExtra {
	id: number;
	kind: ExtraKind;
	title: string;
	// The season folder it sits in, null for the title's own extras.
	seasonNumber: number | null;
	// The folder below its extras folder, such as "Animated Shorts", null for a file directly in it.
	group?: string | null;
	// The episode the extra is about, null when it names none.
	episodeId?: number | null;
	durationSeconds: number | null;
	// A frame of the file once it was probed, else null and the card shows the title's backdrop.
	thumbnailUrl: string | null;
}

export interface WatchTrack {
	id: number;
	title: string;
	trackNumber: number | null;
	discNumber: number | null;
	duration: number | null;
	artist: string | null;
	explicit: boolean;
	playable: boolean;
}

export interface WatchNext {
	mediaType: PlaybackMediaType;
	id: number;
	title: string;
	resumePosition: number;
}

export interface WatchCollectionRef {
	id: number;
	name: string;
}

export interface WatchDetail {
	mediaType: DetailMediaType;
	id: number;
	title: string;
	overview: string | null;
	year: number | null;
	// Minutes.
	runtime: number | null;
	genres: string[];
	keywords: string[];
	certification: string | null;
	rating: number | null;
	backdropPath: string | null;
	posterPath: string | null;
	logoPath: string | null;
	trailerKey: string | null;
	topCast: WatchPerson[];
	directors: WatchPerson[];
	studios: string[];
	seasons: WatchSeason[];
	tracks: WatchTrack[];
	artist: string | null;
	progress: CardProgress | null;
	next: WatchNext | null;
	// The first episode of a show with nothing left to watch. Absent from older servers.
	again?: WatchNext | null;
	collections: WatchCollectionRef[];
	playable: boolean;
	inLibrary: boolean;
	tagline: string | null;
	// Picture then sound badges of the main file, such as 4K, Dolby Vision, Atmos and 5.1.
	badges: string[];
	// Seconds of the main file, or of the next episode's file, when it was probed.
	duration: number | null;
	writers: WatchPerson[];
	actions: WatchDetailActions;
	// The movie's versions when it has two or more files, else empty. Absent from older servers.
	versions?: PlaybackVersion[];
	// The title's own extras, then those of each season, in display order. Empty when the viewer
	// may not play the title.
	extras: WatchExtra[];
	// The first local trailer among the title's own extras, which the Trailer button plays.
	trailerExtraId: number | null;
}

// What the detail page's More menu may offer. Kids profiles get none.
export interface WatchDetailActions {
	canDelete: boolean;
	canDownload: boolean;
	canAnalyze: boolean;
	canEditCollections: boolean;
}

export const NO_DETAIL_ACTIONS: WatchDetailActions = {
	canDelete: false,
	canDownload: false,
	canAnalyze: false,
	canEditCollections: false,
};

export type MediaInfoType = "movie" | "episode" | "anime_episode";

export interface MediaInfoVideo {
	codec: string | null;
	profile: string | null;
	width: number | null;
	height: number | null;
	resolution: string | null;
	hdr: string | null;
	dolbyVisionProfile: number | null;
	bitDepth: number | null;
	frameRate: number | null;
	bitrate: number | null;
}

export interface MediaInfoAudioTrack {
	index: number;
	language: string | null;
	title: string | null;
	codec: string | null;
	profile: string | null;
	channels: number | null;
	channelLayout: string | null;
	bitrate: number | null;
	default: boolean;
}

export interface MediaInfoSubtitleTrack {
	index: number;
	language: string | null;
	title: string | null;
	codec: string | null;
	forced: boolean;
	hearingImpaired: boolean;
	default: boolean;
	external: boolean;
}

export interface MediaInfoFile {
	fileId: number | null;
	fileName: string | null;
	// Sent to accounts that may manage the library, else null.
	path: string | null;
	container: string | null;
	size: number | null;
	duration: number | null;
	bitrate: number | null;
	badges: string[];
	video: MediaInfoVideo | null;
	audioTracks: MediaInfoAudioTrack[];
	subtitleTracks: MediaInfoSubtitleTrack[];
}

export interface MediaInfo {
	mediaType: MediaInfoType;
	id: number;
	files: MediaInfoFile[];
}

export type RequestState = "pending" | "approved" | "denied" | "cancelled";

export interface RequestableResult {
	mediaType: "movie" | "show" | "anime" | "album";
	externalId: number;
	title: string;
	year: number | null;
	posterPath: string | null;
	overview: string | null;
	requestStatus: RequestState | null;
}

export interface WatchSearchResults {
	library: WatchCard[];
	requestable: RequestableResult[];
}

export type CollectionKind = "manual" | "smart" | "franchise" | "seasonal";

export type CollectionSort =
	| "added"
	| "title"
	| "year"
	| "yearDesc"
	| "rating"
	| "manual";

export type RuleField =
	| "genre"
	| "keyword"
	| "studio"
	| "director"
	| "decade"
	| "year"
	| "resolution"
	| "hdr"
	| "addedWithinDays"
	| "mediaType"
	| "certificationMaxAge"
	| "unwatchedInStartedSeries"
	| "tmdbCollection";

export type RuleOperator =
	| "includes"
	| "excludes"
	| "is"
	| "isNot"
	| "gte"
	| "lte"
	| "between"
	| "within";

export type RuleValue = string | number | boolean | (string | number)[];

export interface RuleCondition {
	field: RuleField;
	op: RuleOperator;
	value: RuleValue;
}

export interface CollectionRules {
	match: "all" | "any";
	conditions: RuleCondition[];
}

export interface WatchCollection {
	id: number;
	name: string;
	description: string | null;
	kind: string;
	itemCount: number;
	pinned: boolean;
	posterPath: string | null;
	backdropPath: string | null;
	// False when the user lacks the manage permission of what it holds, and for system collections.
	canEdit: boolean;
	// Kept up to date by Kinora and never edited by hand.
	isSystem: boolean;
	rules: CollectionRules | null;
	// MM-DD days of a seasonal collection's window.
	seasonalStart: string | null;
	seasonalEnd: string | null;
	sort: CollectionSort | null;
}

export interface CollectionItemRef {
	mediaType: DetailMediaType;
	id: number;
}

export interface CollectionInput {
	name?: string;
	description?: string;
	kind?: CollectionKind;
	rules?: CollectionRules;
	seasonalStart?: string;
	seasonalEnd?: string;
	sort?: CollectionSort;
	items?: CollectionItemRef[];
}

export interface RulePreview {
	items: WatchCard[];
	count: number;
	more: boolean;
}

export interface RuleSuggestion {
	name: string;
	count: number;
}

export interface WatchCollectionItems {
	collection: WatchCollection | null;
	items: WatchCard[];
}

export type RandomScope =
	| "library"
	| "genre"
	| "collection"
	| "show"
	| "anime"
	| "artist";

// auto shows HDR when the screen and browser support it, alwaysSdr converts every HDR video
// to SDR, and preferHdr keeps HDR whenever the browser decodes it.
export type HdrMode = "auto" | "alwaysSdr" | "preferHdr";
// The highest picture height played, or the file as it is.
export type QualityLevel =
	| "original"
	| "2160"
	| "1440"
	| "1080"
	| "720"
	| "480";

export interface ViewerProfile {
	id: number;
	name: string;
	avatar: string;
	color: string;
	hasPin: boolean;
	isKids: boolean;
	maxAge: number | null;
	dailyMinutes: number | null;
	// HH:MM in the server's time zone.
	bedtimeStart: string | null;
	bedtimeEnd: string | null;
	// Minutes counted against dailyMinutes today. Only the active profile has it.
	minutesWatchedToday?: number;
	autoplayNext: boolean;
	// Jump past intros and recaps, and past credits, without pressing the skip button.
	autoSkipIntro: boolean;
	autoSkipCredits: boolean;
	// Episodes started on their own in a row before the player asks whether anyone is
	// still watching. Zero never asks.
	stillWatchingAfter: number;
	// How HDR plays, the tone mapping curve, and the quality caps at home and away from it.
	hdrMode?: HdrMode;
	toneMapping?: string;
	maxQuality?: QualityLevel;
	remoteMaxQuality?: QualityLevel;
	startInWatchMode: boolean;
	// Colours from the picture around the video, hidden spoilers of unwatched episodes, and
	// how many trailers play before a movie.
	ambientMode: boolean;
	spoilerFree: boolean;
	cinemaTrailers: number;
	audioLanguage: string | null;
	subtitleLanguage: string | null;
	// How text subtitles look for this profile.
	subtitleStyle: SubtitleStyle;
	// Audio, picture and music player defaults, merged with the defaults. Always set by
	// normalizeProfile.
	playerSettings?: PlayerSettings;
	// Saved equalizer presets.
	eqPresets?: EqPreset[];
	active: boolean;
	// True when the session chose this profile itself. The server may leave it out.
	chosen?: boolean;
}

export interface ProfileInput {
	name?: string;
	avatar?: string;
	color?: string;
	isKids?: boolean;
	maxAge?: number | null;
	dailyMinutes?: number | null;
	bedtimeStart?: string | null;
	bedtimeEnd?: string | null;
	autoplayNext?: boolean;
	autoSkipIntro?: boolean;
	autoSkipCredits?: boolean;
	stillWatchingAfter?: number;
	hdrMode?: HdrMode;
	toneMapping?: string;
	maxQuality?: QualityLevel;
	remoteMaxQuality?: QualityLevel;
	startInWatchMode?: boolean;
	ambientMode?: boolean;
	spoilerFree?: boolean;
	cinemaTrailers?: number;
	audioLanguage?: string | null;
	subtitleLanguage?: string | null;
	subtitleStyle?: SubtitleStyle;
	// Part of the player settings, or null to reset all of them.
	playerSettings?: PlayerSettingsPatch | null;
	eqPresets?: EqPreset[];
	// A new PIN, or null to remove it.
	pin?: string | null;
	// Proof for changing or removing an existing PIN, one of the two.
	currentPin?: string;
	password?: string;
}

export const WATCH_QUERY_KEY = "watch";
// The same keys as lib/api/profiles.ts, so profile changes made anywhere refresh Watch mode.
export const PROFILES_QUERY_KEY = ["viewer-profiles"];
export const ACTIVE_PROFILE_QUERY_KEY = ["viewer-profiles", "active"];

const TMDB_IMAGE_BASE = "https://image.tmdb.org/t/p";

// A TMDB path at the given size, or an absolute Deezer or AniList URL as it is.
export function watchImageUrl(
	path: string | null | undefined,
	size: "w185" | "w342" | "w500" | "w780" | "w1280" | "original" = "w342",
): string | null {
	if (!path) return null;
	if (path.startsWith("http://") || path.startsWith("https://")) return path;
	return `${TMDB_IMAGE_BASE}/${size}${path.startsWith("/") ? "" : "/"}${path}`;
}

export function isDetailMediaType(value: string): value is DetailMediaType {
	return (DETAIL_MEDIA_TYPES as string[]).includes(value);
}

export function isPlayableMediaType(value: string): value is PlaybackMediaType {
	return (
		value === "movie" ||
		value === "episode" ||
		value === "anime_episode" ||
		value === "track"
	);
}

// The Watch detail page of a card, or null for cards that only play.
export function cardDetailHref(card: WatchCard): string | null {
	if (isDetailMediaType(card.mediaType))
		return `/watch/${card.mediaType}/${card.id}`;
	if (
		(card.mediaType === "episode" || card.mediaType === "anime_episode") &&
		card.show
	)
		return `/watch/${card.show.type}/${card.show.id}`;
	return null;
}

// Share of the item played, from 0 to 100, or null when there is nothing to continue.
export function progressPercent(
	progress: CardProgress | WatchProgress | null | undefined,
): number | null {
	return resumePercent(progress);
}

function numberOr(value: unknown, fallback: number | null): number | null {
	return typeof value === "number" && Number.isFinite(value)
		? value
		: fallback;
}

function stringOr(value: unknown): string | null {
	return typeof value === "string" && value !== "" ? value : null;
}

function listOf<T>(value: unknown): T[] {
	return Array.isArray(value) ? (value as T[]) : [];
}

// Times arrive as HH:MM:SS from a time column and are shown and sent as HH:MM.
function shortTime(value: unknown): string | null {
	const text = stringOr(value);
	return text ? text.slice(0, 5) : null;
}

type Raw = Record<string, unknown>;

// Reads a field in camelCase first and in snake_case second.
function field(raw: Raw, camel: string, snake: string): unknown {
	return raw[camel] !== undefined ? raw[camel] : raw[snake];
}

export function normalizeProfile(raw: Raw): ViewerProfile {
	const chosen = field(raw, "chosen", "chosen");
	return {
		id: Number(raw.id),
		name: String(raw.name ?? ""),
		avatar: String(raw.avatar ?? "user"),
		color: String(raw.color ?? "#3b82f6"),
		hasPin: Boolean(field(raw, "hasPin", "has_pin")),
		isKids: Boolean(field(raw, "isKids", "is_kids")),
		maxAge: numberOr(field(raw, "maxAge", "max_age"), null),
		dailyMinutes: numberOr(
			field(raw, "dailyMinutes", "daily_minutes"),
			null,
		),
		bedtimeStart: shortTime(field(raw, "bedtimeStart", "bedtime_start")),
		bedtimeEnd: shortTime(field(raw, "bedtimeEnd", "bedtime_end")),
		...(typeof raw.minutesWatchedToday === "number"
			? { minutesWatchedToday: raw.minutesWatchedToday }
			: {}),
		autoplayNext: field(raw, "autoplayNext", "autoplay_next") !== false,
		autoSkipIntro: Boolean(field(raw, "autoSkipIntro", "auto_skip_intro")),
		autoSkipCredits: Boolean(
			field(raw, "autoSkipCredits", "auto_skip_credits"),
		),
		stillWatchingAfter:
			numberOr(
				field(raw, "stillWatchingAfter", "still_watching_after"),
				DEFAULT_STILL_WATCHING_AFTER,
			) ?? DEFAULT_STILL_WATCHING_AFTER,
		startInWatchMode: Boolean(
			field(raw, "startInWatchMode", "start_in_watch_mode"),
		),
		// Picture settings the server sends, so saving the profile keeps them.
		...(stringOr(field(raw, "hdrMode", "hdr_mode"))
			? {
					hdrMode: stringOr(
						field(raw, "hdrMode", "hdr_mode"),
					) as HdrMode,
				}
			: {}),
		...(stringOr(field(raw, "toneMapping", "tone_mapping"))
			? {
					toneMapping: stringOr(
						field(raw, "toneMapping", "tone_mapping"),
					) as string,
				}
			: {}),
		...(stringOr(field(raw, "maxQuality", "max_quality"))
			? {
					maxQuality: stringOr(
						field(raw, "maxQuality", "max_quality"),
					) as QualityLevel,
				}
			: {}),
		...(stringOr(field(raw, "remoteMaxQuality", "remote_max_quality"))
			? {
					remoteMaxQuality: stringOr(
						field(raw, "remoteMaxQuality", "remote_max_quality"),
					) as QualityLevel,
				}
			: {}),
		ambientMode: Boolean(field(raw, "ambientMode", "ambient_mode")),
		spoilerFree: Boolean(field(raw, "spoilerFree", "spoiler_free")),
		cinemaTrailers:
			numberOr(field(raw, "cinemaTrailers", "cinema_trailers"), 0) ?? 0,
		audioLanguage: stringOr(field(raw, "audioLanguage", "audio_language")),
		subtitleLanguage: stringOr(
			field(raw, "subtitleLanguage", "subtitle_language"),
		),
		subtitleStyle: normalizeSubtitleStyle(
			field(raw, "subtitleStyle", "subtitle_style"),
		),
		playerSettings: normalizePlayerSettings(
			field(raw, "playerSettings", "player_settings"),
		),
		eqPresets: normalizeEqPresets(field(raw, "eqPresets", "eq_presets")),
		active: Boolean(raw.active),
		chosen: typeof chosen === "boolean" ? chosen : undefined,
	};
}

function normalizeCard(raw: Raw): WatchCard {
	return {
		mediaType: raw.mediaType as CardMediaType,
		id: Number(raw.id),
		title: String(raw.title ?? ""),
		subtitle: stringOr(raw.subtitle),
		year: numberOr(raw.year, null),
		posterPath: stringOr(raw.posterPath),
		backdropPath: stringOr(raw.backdropPath),
		stillPath: stringOr(raw.stillPath),
		frameUrl: stringOr(raw.frameUrl),
		progress: (raw.progress as CardProgress | null) ?? null,
		playable: Boolean(raw.playable),
		badge: stringOr(raw.badge),
		show: (raw.show as WatchCard["show"]) ?? null,
	};
}

export function normalizeCards(value: unknown): WatchCard[] {
	return listOf<Raw>(value).map(normalizeCard);
}

function normalizeCollection(raw: Raw): WatchCollection {
	return {
		id: Number(raw.id),
		name: String(raw.name ?? raw.title ?? ""),
		description: stringOr(raw.description),
		kind: String(raw.kind ?? "manual"),
		itemCount: numberOr(field(raw, "itemCount", "item_count"), 0) ?? 0,
		pinned: Boolean(raw.pinned),
		posterPath: stringOr(field(raw, "posterPath", "poster_path")),
		backdropPath: stringOr(field(raw, "backdropPath", "backdrop_path")),
		canEdit: Boolean(field(raw, "canEdit", "can_edit")),
		isSystem: Boolean(field(raw, "isSystem", "is_system")),
		rules: (raw.rules as CollectionRules | null | undefined) ?? null,
		seasonalStart: stringOr(field(raw, "seasonalStart", "seasonal_start")),
		seasonalEnd: stringOr(field(raw, "seasonalEnd", "seasonal_end")),
		sort: (stringOr(raw.sort) as CollectionSort | null) ?? null,
	};
}

export async function getWatchHome(): Promise<WatchHome> {
	const response = await api.get("/watch/home");
	const rows = listOf<Raw>(response.data?.rows).map((row) => ({
		id: String(row.id),
		title: String(row.title ?? ""),
		kind: String(row.kind ?? ""),
		items: normalizeCards(row.items),
		more: Boolean(row.more),
	}));
	return { rows: rows.filter((row) => row.items.length > 0) };
}

export async function getWatchRowPage(
	rowId: string,
	offset: number,
	limit: number,
): Promise<WatchRowPage> {
	const response = await api.get(`/watch/rows/${encodeURIComponent(rowId)}`, {
		params: { offset, limit },
	});
	const data = response.data;
	const items = normalizeCards(Array.isArray(data) ? data : data?.items);
	return {
		items,
		more: Array.isArray(data) ? items.length >= limit : Boolean(data?.more),
	};
}

// The title, overview and images of an item, without its seasons, tracks or progress.
export type WatchSummary = Pick<
	WatchDetail,
	| "mediaType"
	| "id"
	| "title"
	| "overview"
	| "year"
	| "backdropPath"
	| "posterPath"
	| "logoPath"
>;

export async function getWatchSummary(
	mediaType: DetailMediaType,
	id: number,
): Promise<WatchSummary> {
	const response = await api.get(`/watch/item/${mediaType}/${id}`, {
		params: { fields: "summary" },
	});
	const raw = (response.data ?? {}) as Raw;
	return {
		mediaType,
		id,
		title: String(raw.title ?? ""),
		overview: stringOr(raw.overview),
		year: numberOr(raw.year, null),
		backdropPath: stringOr(raw.backdropPath),
		posterPath: stringOr(raw.posterPath),
		logoPath: stringOr(raw.logoPath),
	};
}

export async function getWatchDetail(
	mediaType: DetailMediaType,
	id: number,
): Promise<WatchDetail> {
	const response = await api.get(`/watch/item/${mediaType}/${id}`);
	const raw = (response.data ?? {}) as Raw;
	return {
		mediaType,
		id,
		title: String(raw.title ?? ""),
		overview: stringOr(raw.overview),
		year: numberOr(raw.year, null),
		runtime: numberOr(raw.runtime, null),
		genres: listOf<string>(raw.genres),
		keywords: listOf<string>(raw.keywords),
		certification: stringOr(raw.certification),
		rating: numberOr(raw.rating, null),
		backdropPath: stringOr(field(raw, "backdropPath", "backdrop")),
		posterPath: stringOr(field(raw, "posterPath", "poster")),
		logoPath: stringOr(field(raw, "logoPath", "logo")),
		trailerKey: stringOr(raw.trailerKey),
		topCast: listOf<WatchPerson>(raw.topCast),
		directors: listOf<WatchPerson>(raw.directors),
		studios: listOf<string>(raw.studios),
		seasons: listOf<WatchSeason>(raw.seasons).map((season) => ({
			...season,
			episodes: listOf<WatchEpisode>(season.episodes).map((episode) => ({
				...episode,
				extras: listOf<WatchExtra>(episode.extras),
			})),
			extras: listOf<WatchExtra>(season.extras),
		})),
		tracks: listOf<WatchTrack>(raw.tracks),
		artist: stringOr(field(raw, "artist", "artistName")),
		progress: (raw.progress as CardProgress | null) ?? null,
		next: (raw.next as WatchNext | null) ?? null,
		again: (raw.again as WatchNext | null) ?? null,
		collections: listOf<Raw>(raw.collections).map((entry) => ({
			id: Number(entry.id),
			name: String(entry.name ?? entry.title ?? ""),
		})),
		playable: raw.playable === undefined ? true : Boolean(raw.playable),
		inLibrary: raw.inLibrary !== false,
		tagline: stringOr(raw.tagline),
		badges: listOf<string>(raw.badges),
		duration: numberOr(raw.duration, null),
		writers: listOf<WatchPerson>(raw.writers),
		actions: {
			...NO_DETAIL_ACTIONS,
			...((raw.actions as Partial<WatchDetailActions> | undefined) ?? {}),
		},
		versions: listOf<PlaybackVersion>(raw.versions),
		extras: listOf<WatchExtra>(raw.extras),
		trailerExtraId: numberOr(raw.trailerExtraId, null),
	};
}

export async function getMediaInfo(
	mediaType: MediaInfoType,
	id: number,
): Promise<MediaInfo> {
	const response = await api.get(`/watch/media-info/${mediaType}/${id}`);
	const raw = (response.data ?? {}) as Raw;
	return { mediaType, id, files: listOf<MediaInfoFile>(raw.files) };
}

export type MomentsMediaType = "movie" | "show" | "anime";

// The profile's bookmarks and the account's clips of a movie, show or anime.
export async function getTitleMoments(
	mediaType: MomentsMediaType,
	id: number,
): Promise<{ bookmarks: Bookmark[]; clips: Clip[] }> {
	const response = await api.get(`/watch/item/${mediaType}/${id}/moments`);
	const raw = (response.data ?? {}) as Raw;
	return {
		bookmarks: listOf<Bookmark>(raw.bookmarks),
		clips: listOf<Clip>(raw.clips),
	};
}

// Puts a title at the end of a manual collection.
export async function addToCollection(
	collectionId: number,
	item: CollectionItemRef,
): Promise<void> {
	await api.post(`/watch/collections/${collectionId}/items`, item);
}

export async function removeFromCollection(
	collectionId: number,
	item: CollectionItemRef,
): Promise<void> {
	await api.delete(
		`/watch/collections/${collectionId}/items/${item.mediaType}/${item.id}`,
	);
}

// Removes a movie, show or anime from the library, and its files from disk when deleteFiles is set.
export async function deleteLibraryTitle(
	mediaType: "movie" | "show" | "anime",
	id: number,
	deleteFiles: boolean,
): Promise<void> {
	const path = { movie: "movies", show: "shows", anime: "anime" }[mediaType];
	await api.delete(`/${path}/${id}/delete`, {
		params: { delete_files: deleteFiles },
	});
}

// The type a search can be narrowed to. Music covers albums.
export type WatchSearchType = "movie" | "show" | "anime" | "music";

// Library matches first, then requestable matches from the metadata providers. Accepts
// either separate lists or one list where requestable entries carry requestable: true.
// type narrows both lists, and is left out to search every type.
export async function searchWatch(
	query: string,
	type?: WatchSearchType | null,
): Promise<WatchSearchResults> {
	const response = await api.get("/watch/search", {
		params: type ? { q: query, type } : { q: query },
	});
	const data = (response.data ?? {}) as Raw;
	const mixed = listOf<Raw>(data.results);
	const libraryRaw = data.library ?? mixed.filter((r) => !r.requestable);
	const requestableRaw = listOf<Raw>(
		data.requestable ??
			data.external ??
			mixed.filter((entry) => entry.requestable),
	);
	return {
		library: normalizeCards(libraryRaw),
		requestable: requestableRaw.map((entry) => ({
			mediaType: entry.mediaType as RequestableResult["mediaType"],
			externalId: Number(
				field(entry, "externalId", "external_id") ?? entry.id,
			),
			title: String(entry.title ?? ""),
			year: numberOr(entry.year, null),
			posterPath: stringOr(field(entry, "posterPath", "poster_path")),
			overview: stringOr(entry.overview),
			requestStatus:
				(stringOr(
					field(entry, "requestStatus", "request_status"),
				) as RequestState | null) ?? null,
		})),
	};
}

export async function getRandomCard(
	scope: RandomScope,
	value?: string,
	mediaType?: string,
): Promise<WatchCard | null> {
	try {
		const response = await api.get("/watch/random", {
			params: { scope, value, mediaType },
		});
		return response.data ? normalizeCard(response.data) : null;
	} catch (error) {
		if (axios.isAxiosError(error) && error.response?.status === 404)
			return null;
		throw error;
	}
}

export async function getShuffle(
	scope: RandomScope,
	value?: string,
	mediaType?: string,
): Promise<WatchCard[]> {
	const response = await api.get("/watch/shuffle", {
		params: { scope, value, mediaType },
	});
	const data = response.data;
	return normalizeCards(Array.isArray(data) ? data : data?.items);
}

// includeOutOfSeason adds seasonal collections outside their window.
export async function getWatchCollections(
	includeOutOfSeason = false,
): Promise<WatchCollection[]> {
	const response = await api.get(
		"/watch/collections",
		includeOutOfSeason ? { params: { all: true } } : undefined,
	);
	const data = response.data;
	return listOf<Raw>(Array.isArray(data) ? data : data?.collections).map(
		normalizeCollection,
	);
}

// Items one page of collection items holds.
const COLLECTION_PAGE_SIZE = 200;
// Pages read at most, which covers the largest manual collection.
const COLLECTION_MAX_PAGES = 5;

// The collection and every item of it the viewer may see, in collection order. The server
// answers in pages, so pages are read until it reports no more.
export async function getWatchCollectionItems(
	id: number,
): Promise<WatchCollectionItems> {
	const items: WatchCard[] = [];
	let collection: WatchCollection | null = null;
	for (let page = 0; page < COLLECTION_MAX_PAGES; page++) {
		const response = await api.get(`/watch/collections/${id}/items`, {
			params: {
				offset: page * COLLECTION_PAGE_SIZE,
				limit: COLLECTION_PAGE_SIZE,
			},
		});
		const data = response.data;
		const cards = normalizeCards(Array.isArray(data) ? data : data?.items);
		if (page === 0 && !Array.isArray(data) && data?.collection)
			collection = normalizeCollection(data.collection);
		items.push(...cards);
		if (Array.isArray(data) || !data?.more || cards.length === 0) break;
	}
	return { collection, items };
}

// Every item of a collection the viewer may see, in collection order.
export async function getAllCollectionItems(id: number): Promise<WatchCard[]> {
	return (await getWatchCollectionItems(id)).items;
}

export async function createCollection(
	input: CollectionInput,
): Promise<WatchCollection> {
	const response = await api.post("/watch/collections", input);
	return normalizeCollection(response.data ?? {});
}

export async function updateCollection(
	id: number,
	input: CollectionInput,
): Promise<WatchCollection> {
	const response = await api.patch(`/watch/collections/${id}`, input);
	return normalizeCollection(response.data ?? {});
}

export async function deleteCollection(id: number): Promise<void> {
	await api.delete(`/watch/collections/${id}`);
}

// What unsaved rules match for the active profile, with the first cards.
export async function previewCollectionRules(
	rules: CollectionRules,
	sort?: CollectionSort,
): Promise<RulePreview> {
	const response = await api.post("/watch/collections/preview", {
		rules,
		...(sort && sort !== "manual" ? { sort } : {}),
	});
	const data = (response.data ?? {}) as Raw;
	return {
		items: normalizeCards(data.items),
		count: numberOr(data.count, 0) ?? 0,
		more: Boolean(data.more),
	};
}

// Stored keyword, studio or director names, most used first.
export async function getRuleSuggestions(
	fieldName: "keyword" | "studio" | "director",
): Promise<RuleSuggestion[]> {
	const response = await api.get("/watch/collections/suggestions", {
		params: { field: fieldName },
	});
	return listOf<Raw>(response.data?.values).map((entry) => ({
		name: String(entry.name ?? ""),
		count: numberOr(entry.count, 0) ?? 0,
	}));
}

export async function pinCollection(id: number, pinned: boolean) {
	if (pinned) await api.post(`/watch/collections/${id}/pin`);
	else await api.delete(`/watch/collections/${id}/pin`);
}

export async function getProfiles(): Promise<ViewerProfile[]> {
	const response = await api.get("/profiles");
	const data = response.data;
	return listOf<Raw>(Array.isArray(data) ? data : data?.profiles).map(
		normalizeProfile,
	);
}

export async function getActiveProfile(): Promise<ViewerProfile | null> {
	try {
		const response = await api.get("/profiles/active");
		return response.data ? normalizeProfile(response.data) : null;
	} catch (error) {
		if (axios.isAxiosError(error) && error.response?.status === 404)
			return null;
		throw error;
	}
}

// The create route takes no subtitle style or player settings, so values other than the
// defaults are saved with a second request once the profile exists.
export async function createProfile(
	input: ProfileInput,
): Promise<ViewerProfile> {
	const { subtitleStyle, playerSettings, eqPresets, ...fields } = input;
	const response = await api.post("/profiles", fields);
	const created = normalizeProfile(response.data ?? {});
	const later: ProfileInput = {};
	if (
		subtitleStyle &&
		!sameSubtitleStyle(subtitleStyle, created.subtitleStyle)
	)
		later.subtitleStyle = subtitleStyle;
	if (playerSettings) later.playerSettings = playerSettings;
	if (eqPresets && eqPresets.length > 0) later.eqPresets = eqPresets;
	if (Object.keys(later).length === 0) return created;
	return updateProfile(created.id, later);
}

function sameSubtitleStyle(
	first: SubtitleStyle,
	second: SubtitleStyle,
): boolean {
	return (
		first.size === second.size &&
		first.color.toLowerCase() === second.color.toLowerCase() &&
		first.background === second.background &&
		first.position === second.position &&
		(first.font ?? null) === (second.font ?? null) &&
		(first.sizePercent ?? null) === (second.sizePercent ?? null) &&
		(first.positionPercent ?? null) === (second.positionPercent ?? null) &&
		(first.horizontalPercent ?? null) ===
			(second.horizontalPercent ?? null) &&
		boxColorOf(first) === boxColorOf(second) &&
		boxOpacityOf(first) === boxOpacityOf(second)
	);
}

export async function updateProfile(
	id: number,
	input: ProfileInput,
): Promise<ViewerProfile> {
	const response = await api.patch(`/profiles/${id}`, input);
	return normalizeProfile(response.data ?? {});
}

export async function deleteProfile(id: number): Promise<void> {
	await api.delete(`/profiles/${id}`);
}

export async function selectProfile(id: number, pin?: string): Promise<void> {
	await api.post(`/profiles/${id}/select`, pin ? { pin } : {});
}

// Plain text for a refused PIN or profile choice, with the wait time on a rate limit.
export function describeProfileError(error: unknown): string {
	if (axios.isAxiosError(error)) {
		const status = error.response?.status;
		if (status === 429) {
			const header = error.response?.headers?.["retry-after"];
			const seconds = Number(header);
			return Number.isFinite(seconds) && seconds > 0
				? `Too many tries. Wait ${formatWait(seconds)} and try again.`
				: "Too many tries. Wait a moment and try again.";
		}
		if (status === 401) return "Your sign-in has expired. Sign in again.";
		const detail = (error.response?.data as { detail?: unknown })?.detail;
		if (typeof detail === "string" && detail.trim()) return detail;
		if (status === 403) return "That PIN is wrong.";
		if (!error.response) return "The server could not be reached.";
	}
	return "The profile could not be opened.";
}

function formatWait(seconds: number): string {
	if (seconds < 60) return `${Math.ceil(seconds)} seconds`;
	const minutes = Math.ceil(seconds / 60);
	return minutes === 1 ? "1 minute" : `${minutes} minutes`;
}

// The session id inside the access token, used to remember the profile choice per
// signed-in session. Tokens without one fall back to a shared key.
export function sessionKeyFromToken(cookie: string): string {
	const token = cookie
		.split("; ")
		.find((entry) => entry.startsWith("access_token="))
		?.slice("access_token=".length);
	if (!token) return "none";
	try {
		const payload = token.split(".")[1] ?? "";
		const json = JSON.parse(
			atob(payload.replace(/-/g, "+").replace(/_/g, "/")),
		) as { sid?: unknown; sub?: unknown };
		if (json.sid !== undefined) return `sid-${String(json.sid)}`;
		if (json.sub !== undefined) return `user-${String(json.sub)}`;
	} catch {
		// A token that does not decode uses the shared key.
	}
	return "none";
}

const PROFILE_CHOSEN_PREFIX = "kinora.watch.profileChosen.";

function chosenStorageKey(): string {
	return (
		PROFILE_CHOSEN_PREFIX +
		sessionKeyFromToken(
			typeof document !== "undefined" ? document.cookie : "",
		)
	);
}

export function rememberProfileChosen(profileId: number): void {
	try {
		localStorage.setItem(chosenStorageKey(), String(profileId));
	} catch {
		// Storage can be blocked, the picker then shows again next time.
	}
}

export function readProfileChosen(): boolean {
	try {
		return localStorage.getItem(chosenStorageKey()) !== null;
	} catch {
		return false;
	}
}
