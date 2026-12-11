import type {
	SubtitleBackground,
	SubtitlePosition,
	SubtitleSize,
	SubtitleStyle,
} from "../../api/subtitles";

// Text height per size, in hundredths of the window height. The player fills the window.
const FONT_VIEWPORT_SHARES: Record<SubtitleSize, number> = {
	small: 3,
	medium: 4,
	large: 5.2,
	huge: 6.8,
};

// Height of a cue line as a multiple of its text size.
export const CUE_LINE_HEIGHT = 1.25;

// The font browsers draw WebVTT cues in when no ::cue rule names one.
export const CUE_FONT_FAMILY = "sans-serif";

// Text size of a cue in pixels for a window of the given height.
export function cueFontPixels(
	size: SubtitleSize,
	windowHeight: number,
): number {
	return (FONT_VIEWPORT_SHARES[size] * windowHeight) / 100;
}

const OUTLINE_SHADOW =
	"0 0 4px #000, 0 0 2px #000, 1px 1px 2px #000, -1px -1px 2px #000";

export const SUBTITLE_SIZE_LABELS: Record<SubtitleSize, string> = {
	small: "Small",
	medium: "Medium",
	large: "Large",
	huge: "Huge",
};

export const SUBTITLE_BACKGROUND_LABELS: Record<SubtitleBackground, string> = {
	none: "Plain text",
	shadow: "Outline",
	box: "Dark box",
};

export const SUBTITLE_POSITION_LABELS: Record<SubtitlePosition, string> = {
	bottom: "Bottom",
	raised: "Raised",
};

export const SUBTITLE_COLORS: Array<{ value: string; label: string }> = [
	{ value: "#ffffff", label: "White" },
	{ value: "#ffff00", label: "Yellow" },
	{ value: "#00ffff", label: "Cyan" },
	{ value: "#00ff00", label: "Green" },
	{ value: "#ff80c0", label: "Pink" },
	{ value: "#c0c0c0", label: "Gray" },
];

// The attribute that marks the video element the ::cue rules apply to.
export const CUE_TARGET_ATTRIBUTE = "data-subtitle-target";

// Lines a raised cue sits above the bottom edge. WebVTT counts negative lines upward.
export const RAISED_CUE_LINE = -4;

// CSS for the text cues of the marked video element in the given style.
export function cueStyleRules(style: SubtitleStyle): string {
	const declarations = [
		`color: ${style.color}`,
		`font-size: ${FONT_VIEWPORT_SHARES[style.size]}vh`,
		`line-height: ${CUE_LINE_HEIGHT}`,
		`background-color: ${style.background === "box" ? "rgba(0, 0, 0, 0.75)" : "transparent"}`,
		`text-shadow: ${style.background === "shadow" ? OUTLINE_SHADOW : "none"}`,
	];
	return `video[${CUE_TARGET_ATTRIBUTE}]::cue { ${declarations.join("; ")}; }`;
}

// Text styles of a sample cue drawn over a preview frame of the given height, scaled the
// way the player scales cues to the window.
export function cuePreviewStyle(
	style: SubtitleStyle,
	frameHeight: number,
): {
	color: string;
	fontSize: number;
	lineHeight: number;
	backgroundColor: string;
	textShadow: string;
	fontFamily: string;
} {
	return {
		color: style.color,
		fontSize: (FONT_VIEWPORT_SHARES[style.size] * frameHeight) / 100,
		lineHeight: CUE_LINE_HEIGHT,
		backgroundColor:
			style.background === "box" ? "rgba(0, 0, 0, 0.75)" : "transparent",
		textShadow: style.background === "shadow" ? OUTLINE_SHADOW : "none",
		fontFamily: CUE_FONT_FAMILY,
	};
}

// Distance of a cue's bottom edge from the frame's bottom, as a share of the frame height.
export function cuePreviewBottomShare(position: SubtitlePosition): number {
	return position === "raised" ? 0.2 : 0.06;
}
