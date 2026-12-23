// Moves device downloads along. Asks the server for downloads, waits while the server
// prepares their files, hands ready files to the service worker, which saves them in the
// Origin Private File System in chunks and continues where it stopped, renews licences
// while online and sends watch progress made offline once the server can be reached.
// The agent started by startOfflineAgent runs on every page, so downloads continue while
// the app is open anywhere.

import {
	createDownloads,
	deleteServerDownload,
	getDownload,
	markDownloadStored,
	refreshLicences,
	sendOfflineProgress,
	type CreatedDownloads,
	type DownloadDetail,
	type DownloadQuality,
	type DownloadTarget,
	type ServerDownload,
} from "../api/offline";
import { detectCapabilities } from "../playback/capabilities";
import {
	allDownloads,
	dropProgress,
	queueProgress,
	queuedProgress,
	readDownload,
	removeDownloadRecord,
	updateDownload,
	writeDownload,
	type LocalDownload,
} from "./db";
import { canRecover, needsRefresh } from "./licence";
import { deleteStoredFiles } from "./storage";

// How often the agent looks for work while a download is being prepared or saved.
const BUSY_POLL_MS = 5_000;
// How often the agent renews licences and sends progress when nothing else is going on.
const IDLE_POLL_MS = 10 * 60_000;
// Wait after a progress report before it is sent, so a burst of reports goes as one request.
const PROGRESS_FLUSH_DELAY_MS = 2_000;

const listeners = new Set<() => void>();

// Calls listener whenever a download on this device changes.
export function subscribeOfflineChanges(listener: () => void): () => void {
	listeners.add(listener);
	return () => listeners.delete(listener);
}

function notify(): void {
	listeners.forEach((listener) => listener());
}

function isOnline(): boolean {
	return typeof navigator === "undefined" || navigator.onLine;
}

function recordFrom(
	download: ServerDownload,
	existing: LocalDownload | null,
): LocalDownload {
	return {
		id: download.id,
		sessionId: download.sessionId,
		profileId: download.profileId,
		mediaType: download.mediaType,
		mediaId: download.mediaId,
		quality: download.quality,
		qualityLabel: download.qualityLabel,
		title: download.media?.title ?? existing?.title ?? "Untitled",
		subtitle: download.media?.subtitle ?? null,
		posterUrl: download.media?.posterUrl ?? null,
		duration: existing?.duration ?? null,
		contentType: download.contentType,
		state: "preparing",
		serverProgress: download.progress,
		totalBytes: null,
		storedBytes: 0,
		chunkCount: 0,
		fileUrl: null,
		subtitles: [],
		licence: existing?.licence ?? null,
		refusal: null,
		refusalReason: null,
		error: null,
		createdAt: Date.now(),
		storedAt: null,
	};
}

async function workerRegistration(): Promise<ServiceWorkerRegistration | null> {
	if (typeof navigator === "undefined" || !("serviceWorker" in navigator))
		return null;
	return (await navigator.serviceWorker.getRegistration("/")) ?? null;
}

// Asks the service worker to save a download, continuing from the chunks already saved.
// A worker already saving it ignores the request.
async function pokeWorker(id: number): Promise<void> {
	const registration = await workerRegistration();
	const worker =
		registration?.active ??
		registration?.waiting ??
		registration?.installing;
	worker?.postMessage({ type: "offline-download", id });
}

// Has the service worker keep the downloads page and the files it needs, so it opens without a
// network even when nobody opened it before.
async function saveOfflinePage(): Promise<void> {
	const registration = await workerRegistration();
	const worker = registration?.active ?? registration?.waiting;
	worker?.postMessage({ type: "offline-shell" });
}

async function cancelInWorker(id: number): Promise<void> {
	const registration = await workerRegistration();
	registration?.active?.postMessage({ type: "offline-cancel", id });
}

export async function startDeviceDownload(
	target: DownloadTarget,
	quality: DownloadQuality,
): Promise<CreatedDownloads> {
	const capabilities = await detectCapabilities();
	const created = await createDownloads(target, quality, capabilities);
	for (const download of created.downloads) {
		const existing = await readDownload(download.id);
		if (
			existing &&
			existing.quality === download.quality &&
			existing.state === "stored"
		)
			continue;
		if (existing) {
			await cancelInWorker(download.id);
			await deleteStoredFiles(download.id);
		}
		await writeDownload(recordFrom(download, existing));
	}
	notify();
	void saveOfflinePage();
	void syncOfflineDownloads();
	return created;
}

// Saves on this browser a download the server lists for this device, such as after the
// browser's site data was cleared.
export async function adoptServerDownload(
	download: ServerDownload,
): Promise<void> {
	await deleteStoredFiles(download.id);
	await writeDownload(recordFrom(download, null));
	notify();
	void saveOfflinePage();
	void syncOfflineDownloads();
}

function applyDetail(
	download: LocalDownload,
	detail: DownloadDetail,
): LocalDownload {
	const ready = detail.status === "ready" && !!detail.fileUrl;
	const subtitles = (detail.subtitles ?? []).map((subtitle) => ({
		...subtitle,
		stored:
			download.subtitles.find((item) => item.index === subtitle.index)
				?.stored ?? false,
	}));
	return {
		...download,
		title: detail.media?.title ?? download.title,
		subtitle: detail.media?.subtitle ?? download.subtitle,
		posterUrl: detail.media?.posterUrl ?? download.posterUrl,
		duration: detail.duration ?? download.duration,
		contentType: detail.contentType ?? download.contentType,
		serverProgress: detail.progress,
		error: detail.status === "failed" ? detail.error : null,
		state:
			detail.status === "failed"
				? "failed"
				: ready && download.state === "preparing"
					? "downloading"
					: download.state,
		fileUrl: ready ? detail.fileUrl! : download.fileUrl,
		totalBytes: ready ? (detail.fileBytes ?? null) : download.totalBytes,
		subtitles: ready ? subtitles : download.subtitles,
		licence: detail.licence ?? download.licence,
	};
}

// Fetches a download's state and fresh links from the server and stores them.
async function refreshFromServer(id: number): Promise<LocalDownload | null> {
	let detail: DownloadDetail;
	try {
		detail = await getDownload(id);
	} catch (error) {
		const status = (error as { response?: { status?: number } }).response
			?.status;
		if (status === 404) {
			return updateDownload(id, (download) => ({
				...download,
				state: download.state === "stored" ? "stored" : "failed",
				error: "This download was removed from the device list.",
			}));
		}
		return null;
	}
	return updateDownload(id, (download) => applyDetail(download, detail));
}

async function advanceDownloads(): Promise<void> {
	for (const download of await allDownloads()) {
		if (download.refusal) continue;
		if (
			download.state === "preparing" ||
			((download.state === "downloading" ||
				download.state === "paused") &&
				!download.fileUrl)
		) {
			const updated = await refreshFromServer(download.id);
			if (updated?.state === "downloading") await pokeWorker(download.id);
		} else if (
			download.state === "downloading" ||
			download.state === "paused"
		) {
			await pokeWorker(download.id);
		}
	}
}

let refusedCheckedAt = 0;

// Renews licences that are due, or all of them when force is set. A refused licence stops its
// download from playing. One that can be granted again later is asked for once per idle pass.
export async function renewLicences(force = false): Promise<void> {
	const now = Date.now();
	const checkRefused = force || now - refusedCheckedAt >= IDLE_POLL_MS;
	const due = (await allDownloads()).filter((download) =>
		download.refusal
			? checkRefused && canRecover(download)
			: download.licence && (force || needsRefresh(download)),
	);
	if (checkRefused) refusedCheckedAt = now;
	if (due.length === 0) return;
	const results = await refreshLicences(due.map((item) => item.licence!));
	for (const [index, result] of results.entries()) {
		const download = due[index];
		if (!download) continue;
		await updateDownload(download.id, (current) =>
			result.licence
				? {
						...current,
						licence: result.licence,
						refusal: null,
						refusalReason: null,
					}
				: {
						...current,
						refusal:
							result.message ??
							"This download is no longer allowed to play.",
						refusalReason: result.refusal ?? null,
					},
		);
	}
}

export async function flushOfflineProgress(): Promise<void> {
	const entries = await queuedProgress();
	if (entries.length === 0) return;
	const results = await sendOfflineProgress(
		entries.map((entry) => ({
			licence: entry.licence,
			position: entry.position,
			duration: entry.duration,
			ended: entry.ended,
			recordedAt: entry.recordedAt,
		})),
	);
	// An answered entry is done, applied or not, since a newer position on the server wins. One
	// refused only until the device signs in again or gets its permission back waits for that.
	for (const [index, result] of results.entries()) {
		const entry = entries[index];
		if (!entry) continue;
		if (result.reason === "signedOut" || result.reason === "permission")
			continue;
		await dropProgress(entry);
	}
}

let syncing: Promise<void> | null = null;

// One pass of the agent. Runs once at a time and does nothing while offline.
export function syncOfflineDownloads(forceLicences = false): Promise<void> {
	if (syncing) return syncing;
	syncing = (async () => {
		if (!isOnline()) return;
		try {
			await flushOfflineProgress();
		} catch {
			// The server can't be reached, the entries stay queued.
		}
		try {
			await renewLicences(forceLicences);
		} catch {
			// Licences stay as they are until the next pass.
		}
		try {
			await advanceDownloads();
		} catch {
			// Tried again on the next pass.
		}
		notify();
	})().finally(() => {
		syncing = null;
	});
	return syncing;
}

let flushTimer: ReturnType<typeof setTimeout> | null = null;

// Keeps a position reached in a download, sent to the server now or once it can be reached.
export async function recordOfflineProgress(
	download: LocalDownload,
	position: number,
	duration: number | null,
	ended: boolean,
): Promise<void> {
	if (!download.licence) return;
	await queueProgress({
		downloadId: download.id,
		licence: download.licence,
		position,
		duration,
		ended,
		recordedAt: Date.now() / 1000,
	});
	if (!isOnline()) return;
	if (flushTimer) clearTimeout(flushTimer);
	flushTimer = setTimeout(() => {
		flushTimer = null;
		flushOfflineProgress().catch(() => {});
	}, PROGRESS_FLUSH_DELAY_MS);
}

// Removes a download from this device, and from the server's device list unless the
// server already dropped it.
export async function removeDeviceDownload(id: number): Promise<void> {
	await cancelInWorker(id);
	await deleteStoredFiles(id);
	await removeDownloadRecord(id);
	notify();
	if (isOnline()) {
		try {
			await deleteServerDownload(id);
		} catch {
			// Already gone on the server, or it can't be reached.
		}
	}
}

// Pauses or continues saving a download on this device.
export async function setDownloadPaused(
	id: number,
	paused: boolean,
): Promise<void> {
	if (paused) await cancelInWorker(id);
	await updateDownload(id, (download) =>
		download.state === "downloading" || download.state === "paused"
			? { ...download, state: paused ? "paused" : "downloading" }
			: download,
	);
	notify();
	if (!paused) await pokeWorker(id);
}

interface WorkerMessage {
	type?: string;
	id?: number;
	bytes?: number;
}

async function onWorkerMessage(message: WorkerMessage): Promise<void> {
	if (typeof message.id !== "number") return;
	if (message.type === "offline-needs-link") {
		const updated = await refreshFromServer(message.id);
		if (updated && updated.fileUrl && updated.state === "downloading")
			await pokeWorker(message.id);
	} else if (message.type === "offline-stored") {
		try {
			await markDownloadStored(message.id, message.bytes ?? 0);
		} catch {
			// The server learns the size from the next listing.
		}
	}
	notify();
}

let agentRefs = 0;
let stopAgent: (() => void) | null = null;

// Starts the agent once for the page. Returns a function that stops it with the last user.
export function startOfflineAgent(): () => void {
	agentRefs += 1;
	if (agentRefs === 1) {
		const onMessage = (event: MessageEvent) => {
			const data = event.data as WorkerMessage | null;
			if (data?.type?.startsWith("offline-")) void onWorkerMessage(data);
		};
		const onOnline = () => void syncOfflineDownloads(true);
		navigator.serviceWorker?.addEventListener("message", onMessage);
		window.addEventListener("online", onOnline);
		let lastIdlePass = 0;
		const timer = window.setInterval(async () => {
			const downloads = await allDownloads().catch(() => []);
			const busy = downloads.some(
				(download) =>
					!download.refusal &&
					(download.state === "preparing" ||
						download.state === "downloading"),
			);
			if (busy || Date.now() - lastIdlePass >= IDLE_POLL_MS) {
				lastIdlePass = Date.now();
				await syncOfflineDownloads();
			}
		}, BUSY_POLL_MS);
		void syncOfflineDownloads();
		// The page kept earlier may belong to an app version that was replaced since.
		allDownloads()
			.then((downloads) => {
				if (downloads.length > 0 && isOnline()) void saveOfflinePage();
			})
			.catch(() => {});
		stopAgent = () => {
			navigator.serviceWorker?.removeEventListener("message", onMessage);
			window.removeEventListener("online", onOnline);
			window.clearInterval(timer);
		};
	}
	return () => {
		agentRefs -= 1;
		if (agentRefs === 0 && stopAgent) {
			stopAgent();
			stopAgent = null;
		}
	};
}
