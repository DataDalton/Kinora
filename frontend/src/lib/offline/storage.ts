// Files of downloads in the Origin Private File System. Each download has a folder named
// by its id under DOWNLOADS_FOLDER, holding the file as numbered chunk files and each
// subtitle as subs-{index}.vtt. public/sw-offline.js writes them with the same layout.

export const DOWNLOADS_FOLDER = "kinora-downloads";
export const CHUNK_BYTES = 8 * 1024 * 1024;

export function chunkName(index: number): string {
	return `chunk-${String(index).padStart(6, "0")}`;
}

export function subtitleFileName(index: number): string {
	return `subs-${index}.vtt`;
}

export function isFileSystemSupported(): boolean {
	return (
		typeof navigator !== "undefined" &&
		!!navigator.storage &&
		typeof navigator.storage.getDirectory === "function"
	);
}

async function downloadsFolder(): Promise<FileSystemDirectoryHandle> {
	const root = await navigator.storage.getDirectory();
	return root.getDirectoryHandle(DOWNLOADS_FOLDER, { create: true });
}

async function folderOf(id: number): Promise<FileSystemDirectoryHandle | null> {
	try {
		return await (await downloadsFolder()).getDirectoryHandle(String(id));
	} catch {
		return null;
	}
}

// The saved file as one Blob made of its chunk files. The parts stay on disk, so a large
// file is not read into memory.
export async function storedMedia(
	id: number,
	chunkCount: number,
	contentType: string | null,
): Promise<Blob | null> {
	const folder = await folderOf(id);
	if (!folder) return null;
	const parts: File[] = [];
	for (let index = 0; index < chunkCount; index++) {
		try {
			const handle = await folder.getFileHandle(chunkName(index));
			parts.push(await handle.getFile());
		} catch {
			return null;
		}
	}
	return new Blob(parts, { type: contentType ?? "video/mp4" });
}

export async function storedSubtitle(
	id: number,
	index: number,
): Promise<Blob | null> {
	const folder = await folderOf(id);
	if (!folder) return null;
	try {
		return await (
			await folder.getFileHandle(subtitleFileName(index))
		).getFile();
	} catch {
		return null;
	}
}

export async function deleteStoredFiles(id: number): Promise<void> {
	try {
		await (
			await downloadsFolder()
		).removeEntry(String(id), { recursive: true });
	} catch {
		// Nothing was saved for this download.
	}
}

export interface StorageSummary {
	usedBytes: number | null;
	quotaBytes: number | null;
	persisted: boolean;
	supported: boolean;
}

export async function storageSummary(): Promise<StorageSummary> {
	if (typeof navigator === "undefined" || !navigator.storage?.estimate) {
		return {
			usedBytes: null,
			quotaBytes: null,
			persisted: false,
			supported: false,
		};
	}
	const estimate = await navigator.storage.estimate();
	const persisted = navigator.storage.persisted
		? await navigator.storage.persisted()
		: false;
	return {
		usedBytes: estimate.usage ?? null,
		quotaBytes: estimate.quota ?? null,
		persisted,
		supported: isFileSystemSupported(),
	};
}

// Asks the browser to keep downloads when it runs short of space. Some browsers decide
// without a prompt, from how the site is used.
export async function requestPersistentStorage(): Promise<boolean> {
	if (!navigator.storage?.persist) return false;
	return navigator.storage.persist();
}
