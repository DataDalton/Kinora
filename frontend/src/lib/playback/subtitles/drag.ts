// Lines of text the drag area covers above a cue's bottom edge, and the part of a line it
// reaches below that edge.
const BAND_LINES_ABOVE = 3;
const BAND_LINES_BELOW = 0.5;

// Share of the picture width the drag area spans, around where the text is centered.
const BAND_WIDTH_SHARE = 0.8;

// A drag that ends this close to the middle, in percent, centers the text again.
const CENTER_SNAP_PERCENT = 2;

// Distance in pixels a pointer travels before a press on the subtitles becomes a drag.
export const SUBTITLE_DRAG_START_PX = 6;

export interface PictureBox {
	left: number;
	top: number;
	width: number;
	height: number;
}

// Distance of the cue's bottom edge from the picture's bottom in pixels. Cues at the bottom
// sit above the controls while those show.
export function cueBottomPx(
	percent: number,
	pictureHeight: number,
	clearancePx: number,
): number {
	return Math.max((percent / 100) * pictureHeight, clearancePx);
}

// Whether a point lies on the area the subtitles draw in, where a press can start a drag.
export function inSubtitleBand(
	point: { x: number; y: number },
	box: PictureBox,
	bottomPx: number,
	linePx: number,
	centerPercent = 50,
): boolean {
	if (!(box.width > 0) || !(box.height > 0) || !(linePx > 0)) return false;
	const half = (box.width * BAND_WIDTH_SHARE) / 2;
	// The text moves inward at the edges, and so does the area over it.
	const center = Math.min(
		Math.max((centerPercent / 100) * box.width, half),
		box.width - half,
	);
	const across = point.x - box.left;
	if (across < center - half || across > center + half) return false;
	const fromBottom = box.top + box.height - point.y;
	return (
		fromBottom >= bottomPx - BAND_LINES_BELOW * linePx &&
		fromBottom <= bottomPx + BAND_LINES_ABOVE * linePx
	);
}

// The position percent after a drag that moved the pointer up by the given pixels.
export function draggedPercent(
	startPercent: number,
	movedUpPx: number,
	pictureHeight: number,
	maxPercent: number,
): number {
	if (!(pictureHeight > 0)) return startPercent;
	const next = Math.round(startPercent + (movedUpPx / pictureHeight) * 100);
	return Math.min(Math.max(0, next), maxPercent);
}

// The percent across the picture after a drag that moved the pointer right by the given
// pixels. Null centers the text, which a drag ending near the middle does.
export function draggedHorizontal(
	startPercent: number,
	movedRightPx: number,
	pictureWidth: number,
	maxPercent: number,
): number | null {
	if (!(pictureWidth > 0)) return startPercent === 50 ? null : startPercent;
	const next = Math.min(
		Math.max(
			0,
			Math.round(startPercent + (movedRightPx / pictureWidth) * 100),
		),
		maxPercent,
	);
	return Math.abs(next - 50) <= CENTER_SNAP_PERCENT ? null : next;
}
