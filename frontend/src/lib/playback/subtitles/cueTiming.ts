// Shifts and places the cues of a WebVTT text track. The first adjustment records each
// cue's own times, line and place across the picture, so later adjustments start from those
// and never add up.

interface CueOrigin {
	start: number;
	end: number;
	line: number | "auto" | null;
	position: number | "auto" | null;
	size: number | null;
	positionAlign: string | null;
}

const origins = new WeakMap<TextTrackCue, CueOrigin>();

type PlaceableCue = TextTrackCue & {
	line?: number | "auto" | null;
	snapToLines?: boolean;
	text?: string;
	position?: number | "auto";
	size?: number;
	positionAlign?: string;
};

// Where cues sit across the picture.
export interface CueHorizontal {
	// Percent of the picture width, from the left edge, for the center of the text.
	percent: number;
	// Width of a cue's widest line as a share of the picture width.
	widthShare: (text: string) => number;
}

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
	// Moves cues across the picture. Null or left out keeps the place from the file.
	horizontal?: CueHorizontal | null;
}

// Narrowest cue box in percent of the picture width.
const CUE_SIZE_MIN = 10;

// The box of a cue whose text is centered at the given percent. The box is as wide as the
// text, and a box that would cross a picture edge moves inward, so the text never wraps more
// than it does centered.
export function horizontalCueBox(
	percent: number,
	widthShare: number,
): { size: number; position: number } {
	const size = Math.min(
		100,
		Math.max(CUE_SIZE_MIN, Math.ceil(widthShare * 100)),
	);
	const half = size / 2;
	return {
		size,
		position: Math.min(Math.max(percent, half), 100 - half),
	};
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
				position: "position" in cue ? (cue.position ?? "auto") : null,
				size: "size" in cue ? (cue.size ?? 100) : null,
				positionAlign:
					"positionAlign" in cue
						? (cue.positionAlign ?? "auto")
						: null,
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
		if (origin.position !== null && origin.size !== null) {
			if (adjustment.horizontal) {
				const box = horizontalCueBox(
					adjustment.horizontal.percent,
					adjustment.horizontal.widthShare(cue.text ?? ""),
				);
				cue.size = box.size;
				cue.positionAlign = "center";
				cue.position = box.position;
			} else {
				cue.size = origin.size;
				if (origin.positionAlign !== null)
					cue.positionAlign = origin.positionAlign;
				cue.position = origin.position;
			}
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

// Room kept at the sides of a cue's text, in text sizes, for the box around it and for bold
// or italic text that runs wider than measured.
const CUE_WIDTH_PADDING_EMS = 1.5;

// Measures the widest line of a cue's text as a share of the video width, at most the share
// a line fills before it wraps. Tags take no room.
export function cueWidthMeter(
	fontPx: number,
	videoWidthPx: number,
	fontFamily: string,
): (text: string) => number {
	const width = Math.max(1, videoWidthPx);
	let context: CanvasRenderingContext2D | null | undefined;
	const widthOf = (line: string) => {
		if (context === undefined) {
			try {
				context = document.createElement("canvas").getContext("2d");
			} catch {
				context = null;
			}
			if (context) context.font = `${fontPx}px ${fontFamily}`;
		}
		return context
			? context.measureText(line).width
			: line.length * fontPx * FALLBACK_CHARACTER_WIDTH;
	};
	return (text: string) => {
		const widest = text
			.replace(/<[^>]*>/g, "")
			.split("\n")
			.reduce((most, line) => Math.max(most, widthOf(line)), 0);
		return Math.min(1, (widest + fontPx * CUE_WIDTH_PADDING_EMS) / width);
	};
}
