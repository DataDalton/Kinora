// IndexedDB records of the downloads on this device and the watch progress made offline.
// public/sw-offline.js opens the same database with the same layout, so a change here
// belongs there too.

import type { DownloadQuality, LicenceRefusal } from "../api/offline";
import type { PlaybackMediaType } from "../api/playback";

export const OFFLINE_DB_NAME = "kinora-offline";
export const OFFLINE_DB_VERSION = 1;
export const DOWNLOADS_STORE = "downloads";
export const PROGRESS_STORE = "progress";

// preparing: the server is preparing the file. downloading: the service worker saves it.
// paused: saving stopped, such as when the network dropped, and continues later.
// stored: the whole file is on this device. failed: the server could not prepare it.
export type LocalDownloadState =
	| "preparing"
	| "downloading"
	| "paused"
	| "stored"
	| "failed";

export interface LocalSubtitle {
	index: number;
	language: string | null;
	title: string | null;
	forced: boolean;
	default: boolean;
	url: string | null;
	stored: boolean;
}

export interface LocalDownload {
	id: number;
	sessionId: string;
	// The viewer profile that asked for it. Records from older versions name it in the licence.
	profileId?: number;
	mediaType: PlaybackMediaType;
	mediaId: number;
	quality: DownloadQuality;
	qualityLabel: string;
	title: string;
	subtitle: string | null;
	posterUrl: string | null;
	duration: number | null;
	contentType: string | null;
	state: LocalDownloadState;
	// Share of the server's preparation that is done, from 0 to 1.
	serverProgress: number;
	totalBytes: number | null;
	storedBytes: number;
	// Chunk files written, each CHUNK_BYTES long apart from the last.
	chunkCount: number;
	fileUrl: string | null;
	subtitles: LocalSubtitle[];
	licence: string | null;
	// Set once a licence refresh was refused. The download does not play until a later refresh
	// is granted, such as after signing in again.
	refusal: string | null;
	refusalReason?: LicenceRefusal | null;
	error: string | null;
	createdAt: number;
	storedAt: number | null;
	// Where offline playback last stopped, in seconds.
	position?: number | null;
}

export interface QueuedProgress {
	downloadId: number;
	licence: string;
	position: number;
	duration: number | null;
	ended: boolean;
	recordedAt: number;
}

let opening: Promise<IDBDatabase> | null = null;

export function isOfflineStorageSupported(): boolean {
	return typeof indexedDB !== "undefined";
}

export function openOfflineDb(): Promise<IDBDatabase> {
	if (opening) return opening;
	opening = new Promise((resolve, reject) => {
		const request = indexedDB.open(OFFLINE_DB_NAME, OFFLINE_DB_VERSION);
		request.onupgradeneeded = () => {
			const db = request.result;
			if (!db.objectStoreNames.contains(DOWNLOADS_STORE))
				db.createObjectStore(DOWNLOADS_STORE, { keyPath: "id" });
			if (!db.objectStoreNames.contains(PROGRESS_STORE))
				db.createObjectStore(PROGRESS_STORE, { keyPath: "downloadId" });
		};
		request.onsuccess = () => resolve(request.result);
		request.onerror = () => {
			opening = null;
			reject(request.error);
		};
	});
	return opening;
}

function finish<T>(request: IDBRequest<T>): Promise<T> {
	return new Promise((resolve, reject) => {
		request.onsuccess = () => resolve(request.result);
		request.onerror = () => reject(request.error);
	});
}

async function store(name: string, mode: IDBTransactionMode) {
	const db = await openOfflineDb();
	return db.transaction(name, mode).objectStore(name);
}

export async function allDownloads(): Promise<LocalDownload[]> {
	const items = await finish(
		(await store(DOWNLOADS_STORE, "readonly")).getAll(),
	);
	return (items as LocalDownload[]).sort((a, b) => b.createdAt - a.createdAt);
}

export async function readDownload(id: number): Promise<LocalDownload | null> {
	const item = await finish(
		(await store(DOWNLOADS_STORE, "readonly")).get(id),
	);
	return (item as LocalDownload | undefined) ?? null;
}

export async function writeDownload(download: LocalDownload): Promise<void> {
	await finish((await store(DOWNLOADS_STORE, "readwrite")).put(download));
}

// Applies a change to the stored record, so fields the service worker wrote meanwhile stay.
export async function updateDownload(
	id: number,
	change: (download: LocalDownload) => LocalDownload | null,
): Promise<LocalDownload | null> {
	const current = await readDownload(id);
	if (!current) return null;
	const next = change(current);
	if (next) await writeDownload(next);
	return next;
}

export async function removeDownloadRecord(id: number): Promise<void> {
	await finish((await store(DOWNLOADS_STORE, "readwrite")).delete(id));
	await finish((await store(PROGRESS_STORE, "readwrite")).delete(id));
}

export async function queueProgress(entry: QueuedProgress): Promise<void> {
	await finish((await store(PROGRESS_STORE, "readwrite")).put(entry));
}

export async function queuedProgress(): Promise<QueuedProgress[]> {
	return (await finish(
		(await store(PROGRESS_STORE, "readonly")).getAll(),
	)) as QueuedProgress[];
}

// Removes a queued entry unless a newer position replaced it after it was sent.
export async function dropProgress(entry: QueuedProgress): Promise<void> {
	const current = (await finish(
		(await store(PROGRESS_STORE, "readonly")).get(entry.downloadId),
	)) as QueuedProgress | undefined;
	if (current && current.recordedAt === entry.recordedAt) {
		await finish(
			(await store(PROGRESS_STORE, "readwrite")).delete(entry.downloadId),
		);
	}
}
