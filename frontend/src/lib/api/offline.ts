import { api } from "../api";
import type { DeviceCapabilities } from "../playback/capabilities";
import type { PlaybackMediaType, ShowType } from "./playback";

export type DownloadQuality = "original" | "1080p" | "720p" | "saver" | "audio";
export type ServerDownloadStatus =
	| "queued"
	| "preparing"
	| "ready"
	| "failed"
	| "stored";

export type DownloadTarget =
	| { kind: "item"; mediaType: PlaybackMediaType; mediaId: number }
	| {
			kind: "season";
			showType: ShowType;
			showId: number;
			seasonNumber: number;
	  }
	| { kind: "album"; albumId: number };

export interface DownloadMedia {
	mediaType: PlaybackMediaType;
	mediaId: number;
	title: string;
	subtitle: string | null;
	posterUrl: string | null;
	backdropUrl: string | null;
}

export interface QualityChoice {
	quality: DownloadQuality;
	label: string;
	converted: boolean;
	available: boolean;
	reason: string | null;
	height: number | null;
	estimatedBytes: number | null;
}

export interface DownloadOptions {
	qualities: QualityChoice[];
	defaultQuality: DownloadQuality;
}

export interface ServerDownload {
	id: number;
	sessionId: string;
	profileId: number;
	mediaType: PlaybackMediaType;
	mediaId: number;
	fileId: number;
	quality: DownloadQuality;
	qualityLabel: string;
	status: ServerDownloadStatus;
	progress: number;
	error: string | null;
	sizeBytes: number | null;
	converted: boolean | null;
	contentType: string | null;
	storedAt: string | null;
	createdAt: string | null;
	media: DownloadMedia | null;
}

export interface DownloadSubtitle {
	index: number;
	language: string | null;
	title: string | null;
	forced: boolean;
	default: boolean;
	url: string;
}

// A download of this device. A ready one carries the file link and a licence.
export interface DownloadDetail extends ServerDownload {
	duration: number | null;
	fileUrl?: string;
	fileBytes?: number | null;
	subtitles?: DownloadSubtitle[];
	licence?: string;
}

export interface DownloadDevice {
	sessionId: string;
	deviceName: string;
	browser: string;
	os: string;
	lastSeenAt: string;
	current: boolean;
	downloads: ServerDownload[];
}

export interface DownloadList {
	devices: DownloadDevice[];
	canDownload: boolean;
}

export interface CreatedDownloads {
	downloads: ServerDownload[];
	skipped: {
		mediaType: PlaybackMediaType;
		mediaId: number;
		reason: string;
	}[];
}

export type LicenceRefusal = "invalid" | "removed" | "signedOut" | "permission";

export interface LicenceResult {
	downloadId: number | null;
	licence?: string;
	refusal?: LicenceRefusal;
	message?: string;
}

export interface OfflineProgressReport {
	licence: string;
	position: number;
	duration: number | null;
	ended: boolean;
	// Epoch seconds when the position was reached.
	recordedAt: number;
}

export interface ProgressResult {
	downloadId: number | null;
	applied: boolean;
	reason: string | null;
}

export const DEVICE_DOWNLOADS_QUERY_KEY = "device-downloads";
export const DOWNLOAD_PERMISSION = "playback.download_device";

export async function getDownloadOptions(
	mediaType: PlaybackMediaType,
	mediaId: number,
	capabilities: DeviceCapabilities,
): Promise<DownloadOptions> {
	const { data } = await api.post<DownloadOptions>("/offline/options", {
		mediaType,
		mediaId,
		capabilities,
	});
	return data;
}

export async function createDownloads(
	target: DownloadTarget,
	quality: DownloadQuality,
	capabilities: DeviceCapabilities,
): Promise<CreatedDownloads> {
	const { data } = await api.post<CreatedDownloads>("/offline/downloads", {
		target,
		quality,
		capabilities,
	});
	return data;
}

export async function listDownloads(): Promise<DownloadList> {
	const { data } = await api.get<DownloadList>("/offline/downloads");
	return data;
}

export async function getDownload(id: number): Promise<DownloadDetail> {
	const { data } = await api.get<DownloadDetail>(`/offline/downloads/${id}`);
	return data;
}

export async function markDownloadStored(
	id: number,
	sizeBytes: number,
): Promise<void> {
	await api.post(`/offline/downloads/${id}/stored`, { sizeBytes });
}

export async function deleteServerDownload(id: number): Promise<void> {
	await api.delete(`/offline/downloads/${id}`);
}

export async function refreshLicences(
	licences: string[],
): Promise<LicenceResult[]> {
	const { data } = await api.post<{ results: LicenceResult[] }>(
		"/offline/licences",
		{ licences },
	);
	return data.results;
}

export async function sendOfflineProgress(
	reports: OfflineProgressReport[],
): Promise<ProgressResult[]> {
	const { data } = await api.post<{ results: ProgressResult[] }>(
		"/offline/progress",
		{ reports },
	);
	return data.results;
}

export async function getDownloadSpace(): Promise<{
	gigabytes: number;
	usedBytes: number;
}> {
	const { data } = await api.get("/offline/space");
	return data;
}

export async function saveDownloadSpace(
	gigabytes: number,
): Promise<{ gigabytes: number; usedBytes: number }> {
	const { data } = await api.put("/offline/space", { gigabytes });
	return data;
}
