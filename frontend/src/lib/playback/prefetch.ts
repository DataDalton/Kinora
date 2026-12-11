import { prefetchStart, type VideoMediaType } from "@/lib/api/playerExtras";
import { preloadHls } from "./attachStream";
import { detectCapabilities } from "./capabilities";

// Bytes read from the start of a file played as it is, when the server names none.
const DEFAULT_FIRST_BYTES = 2 * 1024 * 1024;

// Items prefetched on this page, so a card read twice asks once.
const started = new Set<string>();

// Gets an item ready to start while its card has the focus. The player's stream code and the
// device check load now, and the server either sends a link to the first bytes of a file the
// browser plays as it is, which are read and dropped so the connection and the server's cache
// are warm, or prepares the first segments of a stream. Failures are ignored.
export async function prefetchPlayback(
	mediaType: VideoMediaType,
	mediaId: number,
): Promise<void> {
	const key = `${mediaType}:${mediaId}`;
	if (started.has(key)) return;
	started.add(key);
	try {
		preloadHls();
		const capabilities = await detectCapabilities();
		const answer = await prefetchStart(mediaType, mediaId, capabilities);
		if (!answer.firstBytesUrl) return;
		const last = (answer.bytes ?? DEFAULT_FIRST_BYTES) - 1;
		const response = await fetch(answer.firstBytesUrl, {
			headers: { Range: `bytes=0-${last}` },
		});
		await response.arrayBuffer();
	} catch {
		// Playback starts the usual way.
	}
}

// Forgets what was prefetched, for tests.
export function resetPrefetched(): void {
	started.clear();
}
