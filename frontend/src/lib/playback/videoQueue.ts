import type { PlaybackNextItem, SessionMediaType } from "@/lib/api/playback";

// A list of videos started together, such as a shuffled row. It lives in the tab's
// session storage so the play route can find the item after the current one.
const QUEUE_KEY = "kinora.videoQueue";
// A queue older than this is ignored, so an old shuffle never decides what plays next.
const QUEUE_MAX_AGE_MS = 12 * 60 * 60 * 1000;

interface StoredQueue {
	items: PlaybackNextItem[];
	createdAt: number;
}

function readQueue(): StoredQueue | null {
	try {
		const raw = window.sessionStorage.getItem(QUEUE_KEY);
		if (!raw) return null;
		const parsed = JSON.parse(raw) as StoredQueue;
		if (!Array.isArray(parsed.items)) return null;
		if (Date.now() - Number(parsed.createdAt) > QUEUE_MAX_AGE_MS)
			return null;
		return parsed;
	} catch {
		return null;
	}
}

// Stores the videos to play in order. A list of one clears the queue.
export function setVideoQueue(items: PlaybackNextItem[]): void {
	try {
		if (items.length < 2) {
			window.sessionStorage.removeItem(QUEUE_KEY);
			return;
		}
		const stored: StoredQueue = { items, createdAt: Date.now() };
		window.sessionStorage.setItem(QUEUE_KEY, JSON.stringify(stored));
	} catch {
		// Without session storage the shuffle still starts its first video.
	}
}

export function clearVideoQueue(): void {
	setVideoQueue([]);
}

// The queued video after the given one, or null when it is last or not in the queue.
export function queuedNext(
	mediaType: SessionMediaType,
	mediaId: number,
): PlaybackNextItem | null {
	const queue = readQueue();
	if (!queue) return null;
	const index = queue.items.findIndex(
		(item) => item.mediaType === mediaType && item.mediaId === mediaId,
	);
	if (index < 0) return null;
	return queue.items[index + 1] ?? null;
}
