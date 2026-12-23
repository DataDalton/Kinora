import axios from "axios";
import api from "../api";
import type { DeviceCapabilities } from "../playback/capabilities";
import {
	isServerUnreachable,
	UNREACHABLE_MESSAGE,
} from "../playback/reconnect";
import type {
	AudioSettings,
	EqPreset,
	PlaybackLoudness,
	TitlePlayerSettings,
} from "./playerSettings";

export type PlaybackMediaType = "movie" | "episode" | "anime_episode" | "track";
// What a play session starts. An extra follows its movie, show or anime for permissions, and its
// position is kept apart from watch progress.
export type SessionMediaType = PlaybackMediaType | "extra";
export type PlaybackMethod = "direct" | "remux" | "audio" | "transcode";
export type ShowType = "show" | "anime";

export interface PlaybackSessionRequest {
	mediaType: SessionMediaType;
	mediaId: number;
	fileId?: number;
	startPosition?: number;
	audioStreamIndex?: number;
	subtitleStreamIndex?: number | null;
	maxHeight?: number;
	maxBitrate?: number;
	// HDR mode for this session in place of the profile's.
	hdrMode?: "auto" | "alwaysSdr" | "preferHdr";
	// Listen mode, the audio of a movie or episode without its picture.
	audioOnly?: boolean;
	// Remember the version fileId names for the movie, or for the show or anime of an episode.
	rememberVersion?: boolean;
	// Audio settings the server applies while transcoding the audio, for surround over ARC.
	// The web player never sends it.
	serverAudio?: AudioSettings | null;
	capabilities: DeviceCapabilities;
}

// One file of a movie or episode that has several, as the server describes it.
export interface PlaybackVersion {
	fileId: number;
	// Such as "4K Dolby Vision · TrueHD 7.1 Atmos · Extended · 58.2 GB".
	label: string;
	resolution: string | null;
	hdr: string | null;
	audio: string | null;
	edition: string | null;
	sizeBytes: number | null;
	// The file the library records for the item. Other versions sit beside it.
	recorded: boolean;
}

export type VersionMediaType = "movie" | "episode" | "anime_episode";

// What the profile remembers for a title, matched by resolution, HDR format and edition.
export interface RememberedVersion {
	resolution: string | null;
	hdr: string | null;
	edition: string | null;
}

export interface PlaybackVersions {
	mediaType: VersionMediaType;
	mediaId: number;
	versions: PlaybackVersion[];
	// The version a session from this device plays when it names no file.
	defaultFileId: number;
	// The version matching the profile's remembered choice, or null.
	rememberedFileId: number | null;
	remembered: RememberedVersion | null;
}

export interface VersionChoice {
	mediaType: VersionMediaType;
	mediaId: number;
	rememberedFileId: number | null;
	remembered: RememberedVersion | null;
}

// One variant of a session's stream. "v" is the session's own output, lower rungs of an
// adaptive ladder follow as r1, r2 and so on, highest first.
export interface PlaybackRung {
	name: string;
	height: number | null;
	bitrate: number | null;
}

// What the quality menu shows about a session.
export interface PlaybackQuality {
	source: {
		width: number | null;
		height: number | null;
		bitrate: number | null;
		hdrType: string | null;
		dolbyVisionProfile: number | null;
	};
	// The cap in force, its kind (profile, remote, bandwidth or player) and why, strictest first.
	cap: {
		maxHeight: number | null;
		maxBitrate: number | null;
		source: "profile" | "remote" | "bandwidth" | "player";
		reasons: string[];
	} | null;
	remote: boolean;
	rungs: PlaybackRung[];
	toneMap: boolean;
	toneMapMethod: string | null;
	dolbyVisionReshape: boolean;
}

export interface PlaybackAudioTrack {
	index: number;
	language: string | null;
	title: string | null;
	codec: string | null;
	channels: number | null;
	default: boolean;
}

export interface PlaybackSubtitleTrack {
	index: number;
	language: string | null;
	title: string | null;
	codec: string | null;
	forced: boolean;
	default: boolean;
	external: boolean;
	// Signed WebVTT link for text subtitles. Image subtitles have none and are burned in.
	url: string | null;
	// How the browser can draw the track. ASS tracks carry assUrl and PGS tracks supUrl.
	format?: "text" | "ass" | "pgs" | "vobsub" | "other";
	assUrl?: string | null;
	supUrl?: string | null;
	vttUrl?: string | null;
	// The saved delay for this profile and file in milliseconds. Positive shows text later.
	offsetMs?: number;
	hearingImpaired?: boolean;
	// Names the track the same way across sessions of the file, s:<index> or f:<file name>.
	trackKey?: string | null;
}

export interface PlaybackChapter {
	start: number;
	end: number;
	title: string | null;
}

export type PlaybackMarkerKind = "intro" | "recap" | "credits" | "preview";

// A detected part of the file, in seconds. Only markers confident enough to skip arrive.
export interface PlaybackMarker {
	kind: PlaybackMarkerKind;
	start: number;
	end: number;
}

// Seek preview sprite sheets. Each sheet holds columns by rows tiles in time order, one
// tile every interval seconds, so tile n of the file is tile n mod (columns * rows) of
// sheet n div (columns * rows).
export interface PlaybackThumbnails {
	interval: number;
	columns: number;
	rows: number;
	tileWidth: number;
	tileHeight: number;
	sheets: string[];
}

export interface PlaybackNextItem {
	mediaType: SessionMediaType;
	mediaId: number;
	title: string;
	// Still or backdrop of the next item, from servers that send it.
	imageUrl?: string | null;
}

export interface PlaybackSession {
	playSessionId: string;
	// The file this session plays.
	fileId?: number;
	// Every version of the item when it has two or more, else empty. Absent from older servers.
	versions?: PlaybackVersion[];
	// The file of the next part when this file is one part of an episode split over several files.
	nextPartFileId?: number | null;
	method: PlaybackMethod;
	reasons: string[];
	streamType: "file" | "hls";
	streamUrl: string;
	duration: number;
	startPosition: number;
	media: {
		mediaType: SessionMediaType;
		mediaId: number;
		title: string;
		subtitle: string | null;
		posterUrl: string | null;
		backdropUrl: string | null;
		// The movie, show or anime an extra belongs to. Set only for extras.
		owner?: {
			type: "movie" | "show" | "anime";
			id: number;
			title: string;
		} | null;
	};
	video: {
		codec: string | null;
		width: number | null;
		height: number | null;
		hdrType: string | null;
		// Frames per second of the video stream, for frame step. Absent from older servers.
		frameRate?: number | null;
	} | null;
	audioTracks: PlaybackAudioTrack[];
	subtitleTracks: PlaybackSubtitleTrack[];
	chapters: PlaybackChapter[];
	// Intro, recap, credits and preview parts. Absent until the file was analysed.
	markers?: PlaybackMarker[];
	// Absent until the sprite sheets of the file exist.
	thumbnails?: PlaybackThumbnails | null;
	selectedAudioIndex: number | null;
	selectedSubtitleIndex: number | null;
	next: PlaybackNextItem | null;
	// Absent from servers without quality caps.
	quality?: PlaybackQuality;
	// Whether the next item plays when this one ends, from the show's choice or the profile's.
	autoplayNext?: boolean;
	// The profile's choices for the show or anime of an episode. Null for other items.
	showPreferences?: ShowPreferences | null;
	// Lists the font attachments ASS subtitles use. Set only when the file has any.
	fontsUrl?: string | null;
	// The same fonts with links that stay the same across sessions of this file, so the
	// browser keeps them in its cache. Empty or absent from servers without them.
	fonts?: Array<{ name: string; mimetype: string | null; url: string }>;
	// The profile's text subtitle style, in the shape of SubtitleStyle in api/subtitles.
	subtitleStyle?: {
		size?: string;
		color?: string;
		background?: string;
		position?: string;
	} | null;
	// True for a listen mode session, which streams the audio only.
	listen?: boolean;
	// The profile's ambient light around the picture.
	ambientMode?: boolean;
	// The profile hides spoilers and this episode is unwatched, so seek previews ahead stay hidden.
	spoilerFree?: boolean;
	// The profile's player settings with the title's override laid over them, in the shape of
	// PlayerSettings in api/playerSettings. Absent from older servers.
	playerSettings?: unknown;
	// True when the title has its own override of the audio and picture settings.
	playerSettingsRemembered?: boolean;
	// The measured loudness of the selected audio stream, or null until it is measured.
	loudness?: PlaybackLoudness | null;
	// The profile's saved equalizer presets.
	eqPresets?: EqPreset[];
}

// The subtitle a profile last picked for a show, as a language with the forced and
// hearing impaired flags of the track, or turned off.
export interface ShowSubtitleChoice {
	enabled: boolean;
	language?: string | null;
	forced?: boolean;
	hearingImpaired?: boolean;
}

export interface ShowPreferences {
	showType: ShowType | "movie";
	showId: number;
	// Null follows the profile's setting.
	autoplayNext: boolean | null;
	profileAutoplayNext: boolean;
	effectiveAutoplayNext: boolean;
	audioLanguage: string | null;
	subtitle: ShowSubtitleChoice | null;
	// The title's override of the audio and picture settings, or null.
	playerSettings?: TitlePlayerSettings | null;
}

// Fields left out keep their stored value. Null clears a choice.
export interface ShowPreferencesUpdate {
	autoplayNext?: boolean | null;
	audioLanguage?: string | null;
	subtitle?: ShowSubtitleChoice | null;
	playerSettings?: TitlePlayerSettings | null;
}

// A show or anime, or one of their episodes, which stands for its series. A movie keeps its own
// track choices and has no autoplay.
export type ShowPreferenceKind =
	| ShowType
	| "episode"
	| "anime_episode"
	| "movie";

export const SHOW_PREFERENCES_QUERY_KEY = "show-preferences";

export async function getShowPreferences(
	kind: ShowPreferenceKind,
	id: number,
): Promise<ShowPreferences> {
	const response = await api.get(`/playback/show-preferences/${kind}/${id}`);
	return response.data;
}

export async function saveShowPreferences(
	kind: ShowPreferenceKind,
	id: number,
	update: ShowPreferencesUpdate,
): Promise<ShowPreferences> {
	const response = await api.put(
		`/playback/show-preferences/${kind}/${id}`,
		update,
	);
	return response.data;
}

export interface ProgressReport {
	position: number;
	paused: boolean;
	ended?: boolean;
}

// The answer to a progress report. The server ends the session and sends stop with a
// plain reason when the profile reached its daily watch time or its bedtime.
export interface ProgressAnswer {
	stop: boolean;
	reason: string | null;
}

export interface WatchProgress {
	position: number;
	duration: number;
	watched: boolean;
	lastWatchedAt: string | null;
}

export interface NextEpisode {
	mediaType: PlaybackMediaType;
	mediaId: number;
	title: string;
	resumePosition: number;
}

export interface ContinueWatchingItem {
	mediaType: PlaybackMediaType;
	mediaId: number;
	title: string;
	subtitle?: string | null;
	posterUrl?: string | null;
	backdropUrl?: string | null;
	position: number;
	duration: number;
	lastWatchedAt: string | null;
}

export const WATCH_PROGRESS_QUERY_KEY = "watch-progress";
export const NEXT_EPISODE_QUERY_KEY = "playback-next";

// The key the progress endpoint uses for one item, such as "episode:5".
export const PLAYBACK_VERSIONS_QUERY_KEY = "playback-versions";

// The versions of a movie or episode with the one this device plays by default.
export async function getPlaybackVersions(
	mediaType: VersionMediaType,
	mediaId: number,
	capabilities: DeviceCapabilities,
): Promise<PlaybackVersions> {
	const response = await api.post("/playback/versions", {
		mediaType,
		mediaId,
		capabilities,
	});
	return response.data;
}

// Remember a version for the movie, or for the show or anime of an episode. Null forgets it.
export async function saveVersionChoice(
	mediaType: VersionMediaType,
	mediaId: number,
	fileId: number | null,
): Promise<VersionChoice> {
	const response = await api.put(
		`/playback/versions/${mediaType}/${mediaId}/choice`,
		{ fileId },
	);
	return response.data;
}

export function progressKey(mediaType: string, mediaId: number): string {
	return `${mediaType}:${mediaId}`;
}

export async function createPlaybackSession(
	request: PlaybackSessionRequest,
): Promise<PlaybackSession> {
	const response = await api.post("/playback/sessions", request);
	return response.data;
}

// Source, output and encoder details of a live session, for the player's stats overlay.
export interface PlaybackSessionStats {
	playSessionId: string;
	method: PlaybackMethod;
	streamType: "file" | "hls";
	// ffprobe's container names, such as "matroska,webm".
	container: string | null;
	sourceBitrate: number | null;
	video: {
		codec: string | null;
		profile: string | null;
		width: number | null;
		height: number | null;
		fps: number | null;
		pixFmt: string | null;
		hdrType: string | null;
	} | null;
	output: {
		videoAction: string | null;
		videoCodec: string | null;
		height: number | null;
		bitrate: number | null;
		toneMap: boolean;
		burnSubtitle: boolean;
		audioAction: string | null;
		audioCodec: string | null;
		audioChannels: number | null;
		audioBitrate: number | null;
	};
	// Where the video conversion runs, null without one or until it has started.
	encoder: {
		location: "gpu" | "cpu" | "remote";
		hardware: string | null;
		worker: string | null;
		label: string | null;
	} | null;
}

export async function getPlaybackSessionStats(
	playSessionId: string,
): Promise<PlaybackSessionStats> {
	const response = await api.get(`/playback/sessions/${playSessionId}/stats`);
	return response.data;
}

// Sends one progress report. Returns the server's stop answer, or null to keep playing.
export async function reportProgress(
	playSessionId: string,
	report: ProgressReport,
): Promise<ProgressAnswer | null> {
	const response = await api.post(
		`/playback/sessions/${playSessionId}/progress`,
		report,
	);
	const answer = response?.data as Partial<ProgressAnswer> | undefined;
	if (answer && answer.stop === true) {
		return { stop: true, reason: answer.reason ?? null };
	}
	return null;
}

// What the server says about a session whose stream stopped loading. "expired" means its
// record timed out or is gone, so a new session can continue at the same position.
// "stopped" carries the reason when a watch limit or an administrator ended it.
// "unreachable" means the server did not answer, and "unknown" that the session is open.
export type SessionCheck =
	| { kind: "expired" }
	| { kind: "stopped"; reason: string }
	| { kind: "unreachable" }
	| { kind: "unknown" };

export async function checkPlaybackSession(
	playSessionId: string,
	position: number,
): Promise<SessionCheck> {
	try {
		const answer = await reportProgress(playSessionId, {
			position,
			paused: true,
		});
		if (answer?.stop)
			return {
				kind: "stopped",
				reason: answer.reason ?? "This playback session has ended.",
			};
		return { kind: "unknown" };
	} catch (error) {
		if (axios.isAxiosError(error) && error.response?.status === 410)
			return { kind: "expired" };
		return { kind: isServerUnreachable(error) ? "unreachable" : "unknown" };
	}
}

export async function stopPlaybackSession(
	playSessionId: string,
	position: number,
): Promise<void> {
	await api.post(`/playback/sessions/${playSessionId}/stop`, { position });
}

// The stream token carried in the t parameter of a stream URL. Progress and stop calls
// made while the page unloads authenticate with it, since a beacon cannot send headers.
export function streamTokenFromUrl(streamUrl: string): string | null {
	try {
		const base =
			typeof window !== "undefined"
				? window.location.origin
				: "http://localhost";
		return new URL(streamUrl, base).searchParams.get("t");
	} catch {
		return null;
	}
}

function playbackUrl(path: string, token: string): string {
	const base = (api.defaults?.baseURL ?? "/api/v1").replace(/\/$/, "");
	return `${base}${path}?t=${encodeURIComponent(token)}`;
}

// Sends a JSON body that survives the page closing. The body goes as text/plain, which a
// beacon can send cross-origin without a preflight. Falls back to a keepalive fetch where
// sendBeacon is missing or refuses the body.
function sendUnloadSafe(url: string, body: object): boolean {
	const payload = JSON.stringify(body);
	try {
		if (typeof navigator !== "undefined" && navigator.sendBeacon) {
			const blob = new Blob([payload], { type: "text/plain" });
			if (navigator.sendBeacon(url, blob)) return true;
		}
	} catch {
		// Falls through to fetch.
	}
	try {
		void fetch(url, {
			method: "POST",
			body: payload,
			headers: { "Content-Type": "text/plain" },
			keepalive: true,
		}).catch(() => {});
		return true;
	} catch {
		return false;
	}
}

export function beaconProgress(
	playSessionId: string,
	streamToken: string,
	report: ProgressReport,
): boolean {
	return sendUnloadSafe(
		playbackUrl(
			`/playback/sessions/${playSessionId}/progress`,
			streamToken,
		),
		report,
	);
}

export function beaconStop(
	playSessionId: string,
	streamToken: string,
	position: number,
): boolean {
	return sendUnloadSafe(
		playbackUrl(`/playback/sessions/${playSessionId}/stop`, streamToken),
		{ position },
	);
}

export async function getWatchProgress(
	items: Array<{ mediaType: string; mediaId: number }>,
): Promise<Record<string, WatchProgress>> {
	if (items.length === 0) return {};
	const response = await api.get("/playback/progress", {
		params: {
			items: items
				.map((item) => progressKey(item.mediaType, item.mediaId))
				.join(","),
		},
	});
	return response.data ?? {};
}

// Progress of every played episode of a show or anime, keyed by progressKey. One short
// request whatever the episode count.
export async function getSeriesProgress(
	showType: ShowType,
	showId: number,
): Promise<Record<string, WatchProgress>> {
	const response = await api.get(
		`/playback/progress/series/${showType}/${showId}`,
	);
	return response.data ?? {};
}

export async function setWatched(
	mediaType: PlaybackMediaType,
	mediaId: number,
	watched: boolean,
): Promise<void> {
	await api.post("/playback/watched", { mediaType, mediaId, watched });
}

// The episodes a bulk mark covers. The whole show without a season or an episode, else that season
// or everything up to that episode.
export interface SeriesMark {
	showType: ShowType;
	showId: number;
	watched: boolean;
	seasonNumber?: number;
	upToEpisodeId?: number;
}

// Marks many episodes of a show watched or unwatched in one request. Episodes that have not
// aired stay as they are.
export async function setSeriesWatched(mark: SeriesMark): Promise<void> {
	await api.post("/playback/watched/series", mark);
}

// Takes an item off Continue Watching without marking it watched. Playing it brings it back.
export async function removeFromContinue(
	mediaType: PlaybackMediaType,
	mediaId: number,
): Promise<void> {
	await api.delete(`/playback/continue/${mediaType}/${mediaId}`);
}

// The episode to play next for a show or anime, or null when there is nothing left.
export async function getNextEpisode(
	showType: ShowType,
	showId: number,
): Promise<NextEpisode | null> {
	try {
		const response = await api.get(`/playback/next/${showType}/${showId}`);
		return response.data ?? null;
	} catch (error) {
		if (axios.isAxiosError(error) && error.response?.status === 404)
			return null;
		throw error;
	}
}

export async function getContinueWatching(): Promise<ContinueWatchingItem[]> {
	const response = await api.get("/playback/continue");
	return response.data ?? [];
}

// A plain message for a failed session request.
export function describePlaybackError(error: unknown): string {
	if (axios.isAxiosError(error)) {
		const status = error.response?.status;
		const detail = (error.response?.data as { detail?: unknown })?.detail;
		const serverText = typeof detail === "string" ? detail : null;
		if (status === 403)
			return (
				serverText ??
				"Your account does not have permission to play this."
			);
		if (status === 409)
			return "The server is busy converting other streams. Try again in a moment.";
		if (status === 404) return "There is no playable file for this item.";
		if (status === 410)
			return "This playback session has ended. Start it again to keep watching.";
		if (serverText) return serverText;
		if (isServerUnreachable(error)) return UNREACHABLE_MESSAGE;
	}
	return "Playback could not start.";
}
