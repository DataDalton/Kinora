import { api } from "../api";
import type { BackgroundWorkState } from "./backgroundWork";
import type { PlaybackMarkerKind } from "./playback";

export type AnalyzedMediaType =
	| "movie"
	| "show"
	| "anime"
	| "episode"
	| "anime_episode";

export const MEDIA_ANALYSIS_ENABLED_SETTING = "media_analysis_enabled";
export const MEDIA_ANALYSIS_QUERY_KEY = "media-analysis";

export interface StoredMarker {
	kind: PlaybackMarkerKind;
	start: number;
	end: number;
	confidence: number | null;
	source: string | null;
}

export interface AnalyzedFile {
	fileId: number;
	path: string;
	markers: StoredMarker[];
	thumbnails: {
		interval: number;
		columns: number;
		rows: number;
		tileWidth: number;
		tileHeight: number;
		sheetCount: number;
		createdAt: string | null;
	} | null;
	analysis: {
		analyzedAt: string | null;
		error: string | null;
		peers: number;
		stale: boolean;
		thumbnailsRequestedAt: string | null;
		thumbnailsError: string | null;
	};
}

export interface ItemAnalysis {
	mediaType: AnalyzedMediaType;
	mediaId: number;
	files: AnalyzedFile[];
}

export interface MediaAnalysisStatus {
	// Whether analysis runs on its own as files arrive and whenever the server has room.
	enabled: boolean;
	background: BackgroundWorkState;
	analysisWaiting: number;
	thumbnailsWaiting: number;
	analyzedFiles: number;
	failedFiles: number;
	lastAnalyzedAt: string | null;
	lastRun: {
		timestamp: string;
		status: string;
		durationMs: number;
	} | null;
}

export async function getMediaAnalysisStatus(): Promise<MediaAnalysisStatus> {
	const response = await api.get("/media-analysis/status");
	return response.data;
}

export async function getItemAnalysis(
	mediaType: AnalyzedMediaType,
	mediaId: number,
): Promise<ItemAnalysis> {
	const response = await api.get(`/media-analysis/${mediaType}/${mediaId}`);
	return response.data;
}

export async function analyzeItemNow(
	mediaType: AnalyzedMediaType,
	mediaId: number,
): Promise<{ queued: boolean; files: number }> {
	const response = await api.post(`/media-analysis/${mediaType}/${mediaId}`);
	return response.data;
}

export async function saveMediaAnalysisEnabled(
	enabled: boolean,
): Promise<void> {
	await api.put(`/settings/${MEDIA_ANALYSIS_ENABLED_SETTING}`, {
		value: enabled ? "true" : "false",
	});
}

// Starts a pass of video and music analysis now, whether automatic analysis is on or not.
export async function runMediaAnalysisNow(): Promise<{ queued: boolean }> {
	const response = await api.post("/media-analysis/run");
	return response.data;
}
