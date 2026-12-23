// The rule of the server's resumeFrom, so a button names the position playback really starts at.
const MIN_RESUME_SECONDS = 60;
const WATCHED_FRACTION = 0.9;

interface SavedPosition {
	position: number;
	duration: number;
}

// Whether playback continues at the saved position. A watched movie or episode keeps its
// watched mark and still continues while it is played again.
export function canResume(
	progress: SavedPosition | null | undefined,
): progress is SavedPosition {
	return (
		!!progress &&
		progress.duration > 0 &&
		progress.position >= MIN_RESUME_SECONDS &&
		progress.position < progress.duration * WATCHED_FRACTION
	);
}

// Share of the item played, from 0 to 100, or null when there is nothing to continue.
export function resumePercent(
	progress: SavedPosition | null | undefined,
): number | null {
	return canResume(progress)
		? (progress.position / progress.duration) * 100
		: null;
}
