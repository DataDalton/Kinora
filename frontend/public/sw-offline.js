// Kinora service worker, device downloads and the offline app shell. Loaded by sw.js.
//
// To save a download, a page posts {type: "offline-download", id}. The worker reads the
// download's record from IndexedDB, fetches its file from the stream service in byte ranges
// of CHUNK_BYTES and writes each range as its own chunk file in the Origin Private File
// System, then its subtitles. The record counts the chunks written, so a save that stopped,
// because the network dropped, the page closed or the browser ended the worker, continues
// with the next chunk. Writing new chunk files keeps every write small, where appending to
// one large file would copy it on each write. Progress, a stored file, an expired link and
// errors are posted to the open pages. The record layout matches src/lib/offline/db.ts and
// the file layout src/lib/offline/storage.ts.
//
// For the offline shell, the downloads page is kept in a cache whenever it loads, and the app's
// script and style files whenever they load, so the page opens without a network. A page also
// posts {type: "offline-shell"} when a download starts, and the worker then fetches the downloads
// page with every file it names, so it opens offline without having been visited. A page
// that can't be loaded while offline goes to the downloads page.

const OFFLINE_DB_NAME = "kinora-offline";
const OFFLINE_DB_VERSION = 1;
const DOWNLOADS_STORE = "downloads";
const PROGRESS_STORE = "progress";
const DOWNLOADS_FOLDER = "kinora-downloads";
const CHUNK_BYTES = 8 * 1024 * 1024;
const SHELL_CACHE = "kinora-offline-shell-v1";
const OFFLINE_PAGE = "/offline";
// Files of the downloads page fetched at once.
const SHELL_FETCHES = 4;

const activeSaves = new Map();

function openOfflineDb() {
	return new Promise((resolve, reject) => {
		const request = indexedDB.open(OFFLINE_DB_NAME, OFFLINE_DB_VERSION);
		request.onupgradeneeded = () => {
			const db = request.result;
			if (!db.objectStoreNames.contains(DOWNLOADS_STORE))
				db.createObjectStore(DOWNLOADS_STORE, { keyPath: "id" });
			if (!db.objectStoreNames.contains(PROGRESS_STORE))
				db.createObjectStore(PROGRESS_STORE, { keyPath: "downloadId" });
		};
		request.onsuccess = () => resolve(request.result);
		request.onerror = () => reject(request.error);
	});
}

function finish(request) {
	return new Promise((resolve, reject) => {
		request.onsuccess = () => resolve(request.result);
		request.onerror = () => reject(request.error);
	});
}

async function readRecord(id) {
	const db = await openOfflineDb();
	try {
		return (
			(await finish(
				db
					.transaction(DOWNLOADS_STORE)
					.objectStore(DOWNLOADS_STORE)
					.get(id),
			)) ?? null
		);
	} finally {
		db.close();
	}
}

// Changes the stored record in one transaction, so fields a page wrote meanwhile stay.
async function updateRecord(id, change) {
	const db = await openOfflineDb();
	try {
		const store = db
			.transaction(DOWNLOADS_STORE, "readwrite")
			.objectStore(DOWNLOADS_STORE);
		const current = await finish(store.get(id));
		if (!current) return null;
		const next = change(current);
		if (next) await finish(store.put(next));
		return next;
	} finally {
		db.close();
	}
}

function chunkName(index) {
	return `chunk-${String(index).padStart(6, "0")}`;
}

async function downloadFolder(id) {
	const root = await navigator.storage.getDirectory();
	const folder = await root.getDirectoryHandle(DOWNLOADS_FOLDER, {
		create: true,
	});
	return folder.getDirectoryHandle(String(id), { create: true });
}

async function writeFile(folder, name, data) {
	const handle = await folder.getFileHandle(name, { create: true });
	const writable = await handle.createWritable();
	await writable.write(data);
	await writable.close();
}

async function tell(message) {
	const windows = await self.clients.matchAll({
		type: "window",
		includeUncontrolled: true,
	});
	for (const client of windows) client.postMessage(message);
}

function totalFromRange(header) {
	const match = /\/(\d+)\s*$/.exec(header || "");
	return match ? Number(match[1]) : null;
}

// Saves a download's file chunk by chunk, then its subtitles. Returns when it is stored,
// cancelled, out of link time, or stopped by an error.
async function saveDownload(id, control) {
	let record = await readRecord(id);
	if (!record || record.state !== "downloading" || !record.fileUrl) return;
	const folder = await downloadFolder(id);
	while (!control.cancelled) {
		const start = record.chunkCount * CHUNK_BYTES;
		if (record.totalBytes !== null && start >= record.totalBytes) break;
		let response;
		try {
			response = await fetch(record.fileUrl, {
				headers: { Range: `bytes=${start}-${start + CHUNK_BYTES - 1}` },
				cache: "no-store",
			});
		} catch {
			await updateRecord(id, (current) => ({
				...current,
				state: "paused",
			}));
			await tell({ type: "offline-progress", id });
			return;
		}
		if ([401, 403, 410].includes(response.status)) {
			await updateRecord(id, (current) => ({
				...current,
				fileUrl: null,
			}));
			await tell({ type: "offline-needs-link", id });
			return;
		}
		if (response.status === 416) {
			record = await updateRecord(id, (current) => ({
				...current,
				totalBytes: current.storedBytes,
			}));
			break;
		}
		if (
			response.status !== 206 &&
			!(response.status === 200 && start === 0)
		) {
			await updateRecord(id, (current) => ({
				...current,
				state: "paused",
				error: `The server answered ${response.status} while saving.`,
			}));
			await tell({ type: "offline-progress", id });
			return;
		}
		const total =
			response.status === 206
				? totalFromRange(response.headers.get("content-range"))
				: Number(response.headers.get("content-length")) || null;
		const data = await response.arrayBuffer();
		if (control.cancelled) return;
		await writeFile(folder, chunkName(record.chunkCount), data);
		record = await updateRecord(id, (current) => ({
			...current,
			chunkCount: current.chunkCount + 1,
			storedBytes: current.storedBytes + data.byteLength,
			totalBytes:
				response.status === 200
					? data.byteLength
					: (total ?? current.totalBytes),
			error: null,
		}));
		if (!record) return;
		await tell({ type: "offline-progress", id });
		if (response.status === 200) break;
	}
	if (control.cancelled || !record) return;
	for (const subtitle of record.subtitles || []) {
		if (subtitle.stored || !subtitle.url || control.cancelled) continue;
		try {
			const response = await fetch(subtitle.url, { cache: "no-store" });
			if (!response.ok) continue;
			await writeFile(
				folder,
				`subs-${subtitle.index}.vtt`,
				await response.blob(),
			);
			record = await updateRecord(id, (current) => ({
				...current,
				subtitles: current.subtitles.map((item) =>
					item.index === subtitle.index
						? { ...item, stored: true }
						: item,
				),
			}));
		} catch {
			// The subtitle is left out. The video plays without it.
		}
	}
	if (control.cancelled) return;
	record = await updateRecord(id, (current) => ({
		...current,
		state: "stored",
		storedAt: Date.now(),
		fileUrl: null,
		subtitles: current.subtitles.map((item) => ({ ...item, url: null })),
	}));
	await tell({
		type: "offline-stored",
		id,
		bytes: record ? record.storedBytes : 0,
	});
}

function startSave(id) {
	if (activeSaves.has(id)) return activeSaves.get(id).done;
	const control = { cancelled: false };
	control.done = saveDownload(id, control)
		.catch(async (error) => {
			await updateRecord(id, (current) => ({
				...current,
				state: "paused",
				error: String((error && error.message) || error),
			})).catch(() => {});
			await tell({ type: "offline-progress", id });
		})
		.finally(() => activeSaves.delete(id));
	activeSaves.set(id, control);
	return control.done;
}

self.addEventListener("message", (event) => {
	const data = event.data || {};
	if (data.type === "offline-shell") {
		event.waitUntil(saveShell().catch(() => {}));
		return;
	}
	if (typeof data.id !== "number") return;
	if (data.type === "offline-download") {
		event.waitUntil(startSave(data.id));
	} else if (data.type === "offline-cancel") {
		const control = activeSaves.get(data.id);
		if (control) control.cancelled = true;
	}
});

// The offline shell

function isShellAsset(url) {
	return url.pathname.startsWith("/_next/static/");
}

function isOfflinePage(url) {
	return (
		url.pathname === OFFLINE_PAGE ||
		url.pathname.startsWith(`${OFFLINE_PAGE}/`)
	);
}

// The app files a page or a style sheet names. Scripts are also named inside the page's data,
// some without the /_next/ in front, and a style sheet names its fonts from its own folder.
function shellAssetsIn(text) {
	const found = new Set();
	const pattern =
		/(?:(?:\/_next\/)?static\/(?:chunks|css|media)|\.\.\/media)\/[^"'\\\s)?#<>,]+\.(?:js|css|woff2?)/g;
	for (const [name] of text.matchAll(pattern)) {
		if (name.startsWith("../")) found.add(`/_next/static/${name.slice(3)}`);
		else found.add(name.startsWith("/_next/") ? name : `/_next/${name}`);
	}
	return found;
}

// Keeps the downloads page and everything it loads. The page is stored last, so an interrupted
// save never leaves a page whose files are missing.
async function saveShell() {
	const response = await fetch(OFFLINE_PAGE, { cache: "no-store" });
	if (!response.ok || response.redirected) return;
	const cache = await caches.open(SHELL_CACHE);
	const waiting = [...shellAssetsIn(await response.clone().text())];
	const seen = new Set(waiting);
	const saveNext = async () => {
		for (let url = waiting.pop(); url; url = waiting.pop()) {
			const asset = await fetch(url);
			if (!asset.ok) continue;
			if (url.endsWith(".css")) {
				for (const named of shellAssetsIn(await asset.clone().text())) {
					if (!seen.has(named)) waiting.push(named);
					seen.add(named);
				}
			}
			await cache.put(url, asset);
		}
	};
	await Promise.all(Array.from({ length: SHELL_FETCHES }, saveNext));
	await cache.put(OFFLINE_PAGE, response);
}

async function pageFromNetwork(request) {
	const url = new URL(request.url);
	try {
		const response = await fetch(request);
		if (isOfflinePage(url) && response.ok && !response.redirected) {
			const cache = await caches.open(SHELL_CACHE);
			await cache.put(OFFLINE_PAGE, response.clone());
		}
		return response;
	} catch (error) {
		const cache = await caches.open(SHELL_CACHE);
		const shell = await cache.match(OFFLINE_PAGE);
		if (!shell) throw error;
		if (isOfflinePage(url)) return shell;
		return Response.redirect(OFFLINE_PAGE, 302);
	}
}

// Network first, so a rebuilt app never runs old files, with the saved copy while offline.
async function assetWithFallback(request) {
	const cache = await caches.open(SHELL_CACHE);
	try {
		const response = await fetch(request);
		if (response.ok) await cache.put(request, response.clone());
		return response;
	} catch (error) {
		const cached = await cache.match(request);
		if (cached) return cached;
		throw error;
	}
}

self.addEventListener("fetch", (event) => {
	const request = event.request;
	if (request.method !== "GET") return;
	const url = new URL(request.url);
	if (url.origin !== self.location.origin) return;
	if (request.mode === "navigate") {
		event.respondWith(pageFromNetwork(request));
	} else if (isShellAsset(url)) {
		event.respondWith(assetWithFallback(request));
	}
});
