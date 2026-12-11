import api from "../api";
import type { DeviceCapabilities } from "../playback/capabilities";
import type { PlaybackSession } from "./playback";

// File health

export type HealthReportKind = "decode" | "segment" | "stall";

export interface FlaggedFile {
	fileId: number;
	title: string;
	mediaType: string | null;
	mediaId: number | null;
	filePath: string | null;
	flaggedAt: string | null;
	replacementRequestedAt: string | null;
	replacementDownloading: boolean;
	sessions: number;
	countedSessions: number;
	reports: Record<HealthReportKind, number>;
	lastReportAt: string | null;
	release: { infoHash: string; title: string | null } | null;
}

export const FILE_HEALTH_QUERY_KEY = ["file-health"];

// Tells the server about one playback problem of a session. Reports never interrupt playback,
// so a failed request is dropped.
export async function reportPlaybackProblem(report: {
	playSessionId: string;
	kind: HealthReportKind;
	client?: "web" | "tv";
	position?: number | null;
	detail?: string | null;
}): Promise<void> {
	try {
		await api.post("/library-tie-ins/health/reports", {
			client: "web",
			...report,
			detail: report.detail?.slice(0, 500) ?? null,
		});
	} catch {
		// A lost report only delays a flag.
	}
}

export async function getFlaggedFiles(): Promise<{
	files: FlaggedFile[];
	flagSessions: number;
}> {
	const response = await api.get("/library-tie-ins/health");
	return response.data;
}

export async function replaceFlaggedFile(fileId: number): Promise<{
	byHash: boolean;
	byTitle: boolean;
	searching: boolean;
}> {
	const response = await api.post(
		`/library-tie-ins/health/${fileId}/replace`,
	);
	return response.data;
}

export async function dismissFlaggedFile(fileId: number): Promise<void> {
	await api.post(`/library-tie-ins/health/${fileId}/dismiss`);
}

// Arriving soon

export interface ArrivingEpisode {
	mediaType: "episode" | "anime_episode";
	id: number;
	season: number | null;
	episode: number | null;
	title: string | null;
	stillPath: string | null;
	hasFile: boolean;
}

export type ArrivingState =
	| "downloading"
	| "stalled"
	| "queued"
	| "paused"
	| "checking"
	| "error"
	| "finishing"
	| "importing"
	| "waiting";

export interface ArrivingEntry {
	hash: string;
	mediaType: "movie" | "show" | "anime";
	mediaId: number;
	title: string;
	posterPath: string | null;
	backdropPath: string | null;
	episodes: ArrivingEpisode[];
	progress: number;
	state: ArrivingState;
	secondsLeft: number | null;
	speed: number;
}

export const ARRIVING_QUERY_KEY = "arriving";
// Arriving entries are read again this often while shown.
export const ARRIVING_REFRESH_MS = 15_000;

export async function getArriving(
	mediaType?: "movie" | "show" | "anime",
	mediaId?: number,
): Promise<{ entries: ArrivingEntry[]; playWhileDownloading: boolean }> {
	const response = await api.get("/library-tie-ins/arriving", {
		params: mediaType ? { mediaType, mediaId } : undefined,
	});
	return response.data;
}

// "about 20 minutes", "about 2 hours" or "a minute or less".
export function aboutTime(seconds: number): string {
	if (seconds <= 60) return "a minute or less";
	const minutes = Math.round(seconds / 60);
	if (minutes < 60) return `about ${minutes} minutes`;
	const hours = Math.round(minutes / 6) / 10;
	if (hours < 24)
		return `about ${hours === 1 ? "1 hour" : `${String(hours).replace(/\.0$/, "")} hours`}`;
	const days = Math.round(hours / 24);
	return `about ${days === 1 ? "1 day" : `${days} days`}`;
}

// What an entry brings, such as "Episode 6", "Season 2, episodes 1 to 8" or the movie's title.
export function arrivingLabel(entry: ArrivingEntry): string {
	const episodes = entry.episodes;
	if (entry.mediaType === "movie" || episodes.length === 0)
		return entry.title;
	if (episodes.length === 1) {
		const only = episodes[0];
		return only.episode !== null ? `Episode ${only.episode}` : entry.title;
	}
	const seasons = new Set(episodes.map((episode) => episode.season));
	const numbers = episodes
		.map((episode) => episode.episode)
		.filter((value): value is number => value !== null);
	if (seasons.size === 1 && numbers.length === episodes.length) {
		const season = episodes[0].season;
		return `${season !== null ? `Season ${season}, ` : ""}episodes ${Math.min(...numbers)} to ${Math.max(...numbers)}`;
	}
	return `${episodes.length} episodes`;
}

// How far an entry is, without what it brings, such as "In about 20 minutes".
export function arrivingStatus(entry: ArrivingEntry): string {
	const percent = Math.round(entry.progress * 100);
	if (entry.state === "importing" || entry.state === "finishing")
		return "Being added to the library";
	if (entry.secondsLeft !== null && entry.state === "downloading")
		return `In ${aboutTime(entry.secondsLeft)}`;
	if (entry.state === "stalled")
		return `Downloading slowly, ${percent}% so far`;
	if (entry.state === "paused") return "Paused in the download client";
	if (entry.state === "queued" || entry.state === "waiting")
		return "Waiting to download";
	if (entry.state === "error") return "Stopped with an error";
	return `Downloading, ${percent}% so far`;
}

// The sentence Watch mode shows for an entry.
export function arrivingText(entry: ArrivingEntry): string {
	const what = arrivingLabel(entry);
	if (entry.state === "importing" || entry.state === "finishing")
		return `${what} is being added to the library`;
	if (entry.secondsLeft !== null && entry.state === "downloading")
		return `${what} arriving in ${aboutTime(entry.secondsLeft)}`;
	if (entry.state === "stalled")
		return `${what} is downloading slowly, ${Math.round(entry.progress * 100)}% so far`;
	if (entry.state === "paused")
		return `${what} is paused in the download client`;
	if (entry.state === "queued" || entry.state === "waiting")
		return `${what} is waiting to download`;
	if (entry.state === "error") return `${what} stopped with an error`;
	return `${what} is downloading, ${Math.round(entry.progress * 100)}% so far`;
}

// Play while downloading

export interface PartialReadiness {
	hash: string;
	ready: boolean;
	complete: boolean;
	size: number;
	presentBytes: number;
	startBytes: number;
	prefixBytes: number;
	secondsUntilReady: number | null;
	progress: number;
	// Bytes of the file the subtitles inside it are read from, in a session's answer.
	subtitleBytes?: number;
}

export type PartialMediaType = "movie" | "episode" | "anime_episode";

export async function preparePartial(
	mediaType: PartialMediaType,
	mediaId: number,
): Promise<PartialReadiness> {
	const response = await api.post("/library-tie-ins/partial/prepare", {
		mediaType,
		mediaId,
	});
	return response.data;
}

export interface PartialSessionRequest {
	mediaType: PartialMediaType;
	mediaId: number;
	startPosition?: number;
	audioStreamIndex?: number;
	maxHeight?: number;
	hdrMode?: "auto" | "alwaysSdr" | "preferHdr";
	subtitleStreamIndex?: number | null;
	capabilities: DeviceCapabilities;
}

export async function createPartialSession(
	request: PartialSessionRequest,
): Promise<PlaybackSession & { partial: PartialReadiness }> {
	const response = await api.post(
		"/library-tie-ins/partial/sessions",
		request,
	);
	return response.data;
}

export async function getPartialStatus(playSessionId: string): Promise<{
	imported: boolean;
	status: string | null;
	progress: number | null;
	subtitleBytes: number | null;
}> {
	const response = await api.get(
		`/library-tie-ins/partial/sessions/${playSessionId}`,
	);
	return response.data;
}

// Mesh subtitle delays

export interface MeshOffsetSuggestion {
	offsetMs: number;
	members: number;
}

export async function getMeshSubtitleOffsets(
	playSessionId: string,
): Promise<Record<string, MeshOffsetSuggestion>> {
	const response = await api.get("/library-tie-ins/subtitle-offsets", {
		params: { playSessionId },
	});
	return response.data.tracks ?? {};
}
