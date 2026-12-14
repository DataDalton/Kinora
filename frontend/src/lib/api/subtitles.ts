import api from "../api";
import type { PlaybackMediaType, PlaybackSubtitleTrack } from "./playback";

export type SubtitleSize = "small" | "medium" | "large" | "huge";
export type SubtitleBackground = "none" | "shadow" | "box";
export type SubtitlePosition = "bottom" | "raised";
export type SubtitleTypeface =
	| "default"
	| "serif"
	| "mono"
	| "rounded"
	| "condensed";

// How a profile wants text subtitles drawn. Color is a hex value such as #ffffff. Font,
// sizePercent, positionPercent and horizontalPercent are left out by older servers and then
// take their defaults.
export interface SubtitleStyle {
	size: SubtitleSize;
	color: string;
	background: SubtitleBackground;
	position: SubtitlePosition;
	font?: SubtitleTypeface;
	// Text size in percent of the medium size. Null follows the size preset.
	sizePercent?: number | null;
	// Distance of the text from the bottom edge in percent of the picture height. Null
	// follows the position preset.
	positionPercent?: number | null;
	// Where the center of the text sits in percent of the picture width, from the left edge.
	// Null keeps the text centered.
	horizontalPercent?: number | null;
	// Color and opacity percent of the box behind the text, used while the background is the
	// box. Older servers leave them out, and the box is then black and mostly solid.
	boxColor?: string;
	boxOpacity?: number;
}

export const SUBTITLE_SIZE_PERCENT_MIN = 50;
export const SUBTITLE_SIZE_PERCENT_MAX = 300;
export const SUBTITLE_POSITION_PERCENT_MAX = 100;
export const SUBTITLE_HORIZONTAL_PERCENT_MAX = 100;
export const SUBTITLE_BOX_OPACITY_MAX = 100;
export const DEFAULT_SUBTITLE_BOX_COLOR = "#000000";
export const DEFAULT_SUBTITLE_BOX_OPACITY = 75;

export const DEFAULT_SUBTITLE_STYLE: SubtitleStyle = {
	size: "medium",
	color: "#ffffff",
	background: "shadow",
	position: "bottom",
};

const FONTS: SubtitleTypeface[] = [
	"default",
	"serif",
	"mono",
	"rounded",
	"condensed",
];
const SIZES: SubtitleSize[] = ["small", "medium", "large", "huge"];
const BACKGROUNDS: SubtitleBackground[] = ["none", "shadow", "box"];
const POSITIONS: SubtitlePosition[] = ["bottom", "raised"];
const HEX_COLOR = /^#[0-9a-fA-F]{6}$/;

// A stored percent rounded inside its range, kept as null when stored as null and left out
// when missing or not a number.
function percentField<
	K extends "sizePercent" | "positionPercent" | "horizontalPercent",
>(
	key: K,
	value: unknown,
	min: number,
	max: number,
): Partial<Record<K, number | null>> {
	if (value === null) return { [key]: null } as Partial<Record<K, null>>;
	if (typeof value !== "number" || !Number.isFinite(value)) return {};
	return {
		[key]: Math.round(Math.min(Math.max(value, min), max)),
	} as Partial<Record<K, number>>;
}

// Fills missing or unknown style fields from the defaults, so any stored value renders. The
// font, size percent and position percent stay out unless stored, and then draw in the
// player's font and by the size and position presets.
export function normalizeSubtitleStyle(raw: unknown): SubtitleStyle {
	const value = (raw && typeof raw === "object" ? raw : {}) as Record<
		string,
		unknown
	>;
	const pick = <T extends string>(
		options: T[],
		input: unknown,
		fallback: T,
	) => (options.includes(input as T) ? (input as T) : fallback);
	return {
		size: pick(SIZES, value.size, DEFAULT_SUBTITLE_STYLE.size),
		color:
			typeof value.color === "string" && HEX_COLOR.test(value.color)
				? value.color.toLowerCase()
				: DEFAULT_SUBTITLE_STYLE.color,
		background: pick(
			BACKGROUNDS,
			value.background,
			DEFAULT_SUBTITLE_STYLE.background,
		),
		position: pick(
			POSITIONS,
			value.position,
			DEFAULT_SUBTITLE_STYLE.position,
		),
		...(FONTS.includes(value.font as SubtitleTypeface)
			? { font: value.font as SubtitleTypeface }
			: {}),
		...percentField(
			"sizePercent",
			value.sizePercent,
			SUBTITLE_SIZE_PERCENT_MIN,
			SUBTITLE_SIZE_PERCENT_MAX,
		),
		...percentField(
			"positionPercent",
			value.positionPercent,
			0,
			SUBTITLE_POSITION_PERCENT_MAX,
		),
		...percentField(
			"horizontalPercent",
			value.horizontalPercent,
			0,
			SUBTITLE_HORIZONTAL_PERCENT_MAX,
		),
		...(typeof value.boxColor === "string" && HEX_COLOR.test(value.boxColor)
			? { boxColor: value.boxColor.toLowerCase() }
			: {}),
		...(typeof value.boxOpacity === "number" &&
		Number.isFinite(value.boxOpacity)
			? {
					boxOpacity: Math.round(
						Math.min(
							Math.max(value.boxOpacity, 0),
							SUBTITLE_BOX_OPACITY_MAX,
						),
					),
				}
			: {}),
	};
}

// One subtitle found by an online provider.
export interface SubtitleSearchResult {
	id: string;
	provider: string;
	language: string | null;
	releaseName: string | null;
	hearingImpaired: boolean;
	forced: boolean;
	score: number | null;
	// True when the subtitle was made for this exact release of the file.
	matchesRelease: boolean;
}

// A font attached to the media file, used by ASS subtitles.
export interface SubtitleFont {
	name: string;
	mimetype: string | null;
	url: string;
}

export type SubtitleSyncState = "running" | "done" | "failed";

// A sync job as the player tracks it.
export interface SubtitleSyncJob {
	taskId: string;
	state: SubtitleSyncState;
	// Share of the work done from 0 to 1, or null while the server reports none.
	progress: number | null;
	track: PlaybackSubtitleTrack | null;
	error: string | null;
}

interface MediaRef {
	mediaType: PlaybackMediaType;
	mediaId: number;
}

// The item and the live playback session a subtitle change applies to. With playSessionId the
// server also adds a new track to that session, with its stream links.
export interface SubtitleTarget extends MediaRef {
	fileId?: number;
	playSessionId?: string | null;
}

// A stored subtitle delay. trackKey names the track the way the server stores its offset.
export interface SavedSubtitleOffset {
	fileId: number | null;
	track: number;
	trackKey: string | null;
	offsetMs: number;
}

type Raw = Record<string, unknown>;

// The request fields naming the file and the live session, leaving out the unset ones.
function targetFields(
	target: SubtitleTarget,
	withFile: boolean,
): Record<string, unknown> {
	return {
		mediaType: target.mediaType,
		mediaId: target.mediaId,
		...(withFile && target.fileId !== undefined
			? { fileId: target.fileId }
			: {}),
		...(target.playSessionId
			? { playSessionId: target.playSessionId }
			: {}),
	};
}

function textOr(value: unknown): string | null {
	return typeof value === "string" && value !== "" ? value : null;
}

function normalizeResult(raw: Raw): SubtitleSearchResult {
	const score = Number(raw.score);
	return {
		id: String(raw.id ?? ""),
		provider: String(raw.provider ?? ""),
		language: textOr(raw.language),
		releaseName: textOr(raw.releaseName),
		hearingImpaired: raw.hearingImpaired === true,
		forced: raw.forced === true,
		score: Number.isFinite(score) ? score : null,
		matchesRelease: raw.matchesRelease === true,
	};
}

export async function searchSubtitles(
	media: MediaRef,
	language: string,
): Promise<SubtitleSearchResult[]> {
	const response = await api.get("/subtitles/search", {
		params: { ...media, language },
	});
	const data = response.data;
	const list = Array.isArray(data) ? data : data?.results;
	return Array.isArray(list) ? list.map(normalizeResult) : [];
}

// Saves a search result next to the file and returns it as a playable track.
export async function downloadSubtitle(
	target: SubtitleTarget,
	resultId: string,
): Promise<PlaybackSubtitleTrack> {
	const response = await api.post("/subtitles/download", {
		...targetFields(target, false),
		resultId,
	});
	return response.data;
}

const DONE_STATES = ["done", "success", "succeeded", "completed", "complete"];
const FAILED_STATES = ["failed", "failure", "error", "revoked"];

// Reads a status answer into a job. Progress may arrive as a share or a percentage.
export function normalizeSyncJob(raw: Raw, taskId: string): SubtitleSyncJob {
	const status = String(raw.status ?? raw.state ?? "").toLowerCase();
	const state: SubtitleSyncState = DONE_STATES.includes(status)
		? "done"
		: FAILED_STATES.includes(status)
			? "failed"
			: "running";
	const rawProgress = Number(raw.progress);
	const progress =
		raw.progress === null ||
		raw.progress === undefined ||
		!Number.isFinite(rawProgress)
			? null
			: Math.min(
					1,
					Math.max(
						0,
						rawProgress > 1 ? rawProgress / 100 : rawProgress,
					),
				);
	const track = raw.track && typeof raw.track === "object" ? raw.track : null;
	return {
		taskId: String(raw.taskId ?? raw.task_id ?? raw.id ?? taskId),
		state,
		progress: state === "done" ? 1 : progress,
		track: track as PlaybackSubtitleTrack | null,
		error: textOr(raw.error) ?? textOr(raw.detail),
	};
}

// Queues an alignment of a text subtitle to the audio track.
export async function startSubtitleSync(
	target: SubtitleTarget,
	track: number,
): Promise<SubtitleSyncJob> {
	const response = await api.post("/subtitles/sync", {
		...targetFields(target, true),
		track,
	});
	return normalizeSyncJob(response.data ?? {}, "");
}

export async function getSubtitleSyncStatus(
	taskId: string,
): Promise<SubtitleSyncJob> {
	const response = await api.get(
		`/subtitles/sync/${encodeURIComponent(taskId)}`,
	);
	return normalizeSyncJob(response.data ?? {}, taskId);
}

// Stores the subtitle delay for the active profile and this file.
export async function saveSubtitleOffset(
	target: SubtitleTarget,
	track: number,
	offsetMs: number,
): Promise<SavedSubtitleOffset> {
	const response = await api.put("/subtitles/offset", {
		...targetFields(target, true),
		track,
		offsetMs,
	});
	const data = (response?.data ?? {}) as Raw;
	const stored = Number(data.offsetMs);
	const fileId = Number(data.fileId);
	return {
		fileId: Number.isInteger(fileId) ? fileId : null,
		track,
		trackKey: textOr(data.trackKey),
		offsetMs: Number.isFinite(stored) ? stored : offsetMs,
	};
}

// Saves the subtitle style on a profile through the profile update.
export async function saveSubtitleStyle(
	profileId: number,
	style: SubtitleStyle,
): Promise<void> {
	await api.patch(`/profiles/${profileId}`, { subtitleStyle: style });
}

// Lists the fonts attached to the file. The list URL carries its own stream token.
export async function listSubtitleFonts(
	fontsUrl: string,
): Promise<SubtitleFont[]> {
	const response = await fetch(absoluteUrl(fontsUrl));
	if (!response.ok) return [];
	const data = (await response.json()) as unknown;
	if (!Array.isArray(data)) return [];
	return data
		.filter(
			(entry): entry is Raw =>
				!!entry && typeof entry === "object" && "url" in entry,
		)
		.map((entry) => ({
			name: String(entry.name ?? ""),
			mimetype: textOr(entry.mimetype),
			url: absoluteUrl(String(entry.url)),
		}));
}

// Resolves a server path against the page, for workers that resolve against their own URL.
export function absoluteUrl(url: string): string {
	const base =
		typeof window !== "undefined"
			? window.location.href
			: "http://localhost/";
	try {
		return new URL(url, base).href;
	} catch {
		return url;
	}
}
