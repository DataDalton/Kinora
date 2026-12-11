// Shifts and places the cues of a WebVTT text track. The first adjustment records each
// cue's own times and line, so later adjustments start from those and never add up.

interface CueOrigin {
	start: number;
	end: number;
	line: number | "auto" | null;
}

const origins = new WeakMap<TextTrackCue, CueOrigin>();

type PlaceableCue = TextTrackCue & {
	line?: number | "auto" | null;
	snapToLines?: boolean;
	text?: string;
};

// Space kept free along the bottom of the video, such as the player controls while they show.
export interface CueClearance {
	// Height of the space in pixels.
	bottomPx: number;
	// Height of one cue line in pixels, the step the browser moves a cue per line number.
	linePx: number;
	// Lines the browser draws for a cue's text, counting the lines that wrap.
	lineCount: (text: string) => number;
}

export interface CueAdjustment {
	// Delay in seconds. Positive shows each cue later.
	offsetSeconds: number;
	// The line to put cues on, or null to keep the line from the file.
	line: number | null;
	// Lifts cues anchored to the bottom above this space. Cues placed elsewhere keep their line.
	clearance?: CueClearance | null;
}

// The line number that keeps a bottom anchored cue clear of the space. A negative line puts
// the cue's first line that many steps above the bottom edge, and the cue's other lines below
// it, so the cue needs one step per line on top of the steps the space covers.
export function clearedLine(
	line: number | "auto",
	text: string,
	clearance: CueClearance,
): number | "auto" {
	if (clearance.bottomPx <= 0 || clearance.linePx <= 0) return line;
	if (line !== "auto" && line >= 0) return line;
	const steps =
		Math.ceil(clearance.bottomPx / clearance.linePx) +
		Math.max(1, clearance.lineCount(text));
	const current = line === "auto" ? 1 : -line;
	return -Math.max(current, steps);
}

// Returns the number of cues adjusted, which is zero while the track has not loaded.
// Percentage lines are left where they are, since only snapped lines count from the bottom.
export function adjustCues(
	track: TextTrack,
	adjustment: CueAdjustment,
): number {
	const cues = track.cues;
	if (!cues) return 0;
	for (let position = 0; position < cues.length; position++) {
		const cue = cues[position] as PlaceableCue;
		let origin = origins.get(cue);
		if (!origin) {
			origin = {
				start: cue.startTime,
				end: cue.endTime,
				line: "line" in cue ? (cue.line ?? "auto") : null,
			};
			origins.set(cue, origin);
		}
		const start = Math.max(0, origin.start + adjustment.offsetSeconds);
		const end = Math.max(start, origin.end + adjustment.offsetSeconds);
		// Setting the end first keeps the start never past the end in between.
		if (end >= cue.startTime) {
			cue.endTime = end;
			cue.startTime = start;
		} else {
			cue.startTime = start;
			cue.endTime = end;
		}
		if (origin.line !== null) {
			const line = adjustment.line ?? origin.line;
			cue.line =
				adjustment.clearance && cue.snapToLines !== false
					? clearedLine(line, cue.text ?? "", adjustment.clearance)
					: line;
		}
	}
	return cues.length;
}

// Share of the video width a cue's text fills before it wraps. Browsers keep a little room at
// each side, so a line wraps a bit before the full width.
const CUE_TEXT_WIDTH_SHARE = 0.94;

// Width of a character as a share of the text size, for when no canvas can measure the text.
const FALLBACK_CHARACTER_WIDTH = 0.6;

// Counts the lines a cue's text takes at the given text size and video width: one per line
// in the text, plus one for each wrap. Tags such as <i> and <v Name> take no room.
export function cueLineCounter(
	fontPx: number,
	videoWidthPx: number,
	fontFamily: string,
): (text: string) => number {
	const available = Math.max(1, videoWidthPx * CUE_TEXT_WIDTH_SHARE);
	// The canvas is made on the first count, so a track without cues needs none.
	let context: CanvasRenderingContext2D | null | undefined;
	const measure = () => {
		if (context === undefined) {
			try {
				context = document.createElement("canvas").getContext("2d");
			} catch {
				context = null;
			}
			if (context) context.font = `${fontPx}px ${fontFamily}`;
		}
		return context;
	};
	const widthOf = (line: string) => {
		const canvas = measure();
		return canvas
			? canvas.measureText(line).width
			: line.length * fontPx * FALLBACK_CHARACTER_WIDTH;
	};
	return (text: string) =>
		text
			.replace(/<[^>]*>/g, "")
			.split("\n")
			.reduce(
				(lines, line) =>
					lines + Math.max(1, Math.ceil(widthOf(line) / available)),
				0,
			);
}
