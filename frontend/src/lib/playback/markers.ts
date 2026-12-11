import type {
	PlaybackMarker,
	PlaybackMarkerKind,
	PlaybackThumbnails,
} from "@/lib/api/playback";

// Without a credits marker the next episode card appears this long before the end.
export const UP_NEXT_LEAD_SECONDS = 30;
// Seconds the next episode card counts down before the next episode starts.
export const UP_NEXT_COUNTDOWN_SECONDS = 10;
// Episodes in a row without input before the player asks whether anyone is watching.
export const DEFAULT_STILL_WATCHING_AFTER = 3;
// A marker ending this close to its start is ignored.
const MIN_MARKER_SECONDS = 1;

export const SKIP_LABELS: Record<PlaybackMarkerKind, string> = {
	intro: "Skip intro",
	recap: "Skip recap",
	credits: "Skip credits",
	preview: "Skip preview",
};

// The usable markers of a session, ordered by start.
export function usableMarkers(
	markers: PlaybackMarker[] | null | undefined,
): PlaybackMarker[] {
	return (markers ?? [])
		.filter(
			(marker) =>
				Number.isFinite(marker.start) &&
				Number.isFinite(marker.end) &&
				marker.end - marker.start >= MIN_MARKER_SECONDS,
		)
		.sort((first, second) => first.start - second.start);
}

// The marker playing at the given time, or null.
export function markerAt(
	markers: PlaybackMarker[],
	time: number,
): PlaybackMarker | null {
	return (
		markers.find((marker) => time >= marker.start && time < marker.end) ??
		null
	);
}

// The position where the next episode card appears. The first credits marker that runs
// into the last part of the file wins, otherwise the card appears UP_NEXT_LEAD_SECONDS
// before the end. Null while the duration is unknown.
export function upNextStart(
	markers: PlaybackMarker[],
	duration: number,
): number | null {
	if (!(duration > 0)) return null;
	const credits = markers.find(
		(marker) =>
			marker.kind === "credits" &&
			marker.start > duration / 2 &&
			marker.start < duration,
	);
	if (credits) return credits.start;
	return Math.max(0, duration - UP_NEXT_LEAD_SECONDS);
}

export interface ThumbnailTile {
	url: string;
	// Offset of the tile inside its sheet, in pixels.
	x: number;
	y: number;
	width: number;
	height: number;
}

// The sprite tile showing the given time, or null without usable sheets.
export function thumbnailTileAt(
	thumbnails: PlaybackThumbnails | null | undefined,
	time: number,
): ThumbnailTile | null {
	if (!thumbnails || thumbnails.sheets.length === 0) return null;
	const { interval, columns, rows, tileWidth, tileHeight, sheets } =
		thumbnails;
	if (!(interval > 0) || columns < 1 || rows < 1) return null;
	const perSheet = columns * rows;
	const lastTile = sheets.length * perSheet - 1;
	const tile = Math.min(
		Math.max(0, Math.floor(Math.max(0, time) / interval)),
		lastTile,
	);
	const sheet = Math.floor(tile / perSheet);
	const inSheet = tile % perSheet;
	return {
		url: sheets[sheet],
		x: (inSheet % columns) * tileWidth,
		y: Math.floor(inSheet / columns) * tileHeight,
		width: tileWidth,
		height: tileHeight,
	};
}

// Counts the episodes the tab started on its own in a row. Session storage keeps the count
// across the player reloading for each episode. Any input sets it back to zero.
const STREAK_KEY = "kinora.autoplayStreak";

export function autoplayStreak(): number {
	try {
		const value = Number(window.sessionStorage.getItem(STREAK_KEY));
		return Number.isFinite(value) && value > 0 ? Math.floor(value) : 0;
	} catch {
		return 0;
	}
}

export function setAutoplayStreak(count: number): void {
	try {
		if (count > 0) window.sessionStorage.setItem(STREAK_KEY, String(count));
		else window.sessionStorage.removeItem(STREAK_KEY);
	} catch {
		// Without session storage the prompt never appears.
	}
}
