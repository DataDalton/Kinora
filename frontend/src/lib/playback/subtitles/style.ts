import {
	DEFAULT_SUBTITLE_BOX_COLOR,
	DEFAULT_SUBTITLE_BOX_OPACITY,
} from "../../api/subtitles";
import type {
	SubtitleBackground,
	SubtitleTypeface,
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

// Web-safe font stacks for text subtitles, with a generic family last so every device draws
// something close. Default keeps the browser's own cue font.
export const SUBTITLE_FONTS: Array<{
	value: SubtitleTypeface;
	label: string;
	family: string;
}> = [
	{ value: "default", label: "Default", family: CUE_FONT_FAMILY },
	{
		value: "serif",
		label: "Serif",
		family: 'Georgia, "Times New Roman", serif',
	},
	{
		value: "mono",
		label: "Monospace",
		family: '"Courier New", Courier, monospace',
	},
	{
		value: "rounded",
		label: "Rounded",
		family: '"Arial Rounded MT Bold", "Varela Round", Nunito, "Trebuchet MS", sans-serif',
	},
	{
		value: "condensed",
		label: "Condensed",
		family: '"Arial Narrow", "Roboto Condensed", "Liberation Sans Narrow", sans-serif',
	},
];

function fontOf(style: SubtitleStyle) {
	return (
		SUBTITLE_FONTS.find((font) => font.value === style.font) ??
		SUBTITLE_FONTS[0]
	);
}

// The font family a style draws text cues in.
export function cueFontFamily(style: SubtitleStyle): string {
	return fontOf(style).family;
}

// The size preset as a percent of the medium size, where the size slider starts.
export function presetSizePercent(size: SubtitleSize): number {
	return Math.round(
		(FONT_VIEWPORT_SHARES[size] / FONT_VIEWPORT_SHARES.medium) * 100,
	);
}

// The text size of a style in percent of the medium size, its own or its preset's.
export function sizePercentOf(style: SubtitleStyle): number {
	return typeof style.sizePercent === "number"
		? style.sizePercent
		: presetSizePercent(style.size);
}

// Text height in hundredths of the window height. A size percent replaces the preset.
function viewportShare(
	size: SubtitleSize,
	sizePercent?: number | null,
): number {
	const share =
		typeof sizePercent === "number" && sizePercent > 0
			? (FONT_VIEWPORT_SHARES.medium * sizePercent) / 100
			: FONT_VIEWPORT_SHARES[size];
	return Math.round(share * 100) / 100;
}

// How much larger a style draws than its size preset alone, one without a size percent.
export function sizeRatioOf(style: SubtitleStyle): number {
	return (
		viewportShare(style.size, style.sizePercent) /
		FONT_VIEWPORT_SHARES[style.size]
	);
}

// Text size of a cue in pixels for a window of the given height.
export function cueFontPixels(
	size: SubtitleSize,
	windowHeight: number,
	sizePercent?: number | null,
): number {
	return (viewportShare(size, sizePercent) * windowHeight) / 100;
}

// The WebVTT line that puts a cue's bottom edge about the given percent of the picture
// height above its bottom. Negative lines count up from the bottom, -1 being the last line.
export function cueLineForPercent(
	percent: number,
	pictureHeight: number,
	linePx: number,
): number {
	if (!(linePx > 0) || !(pictureHeight > 0)) return -1;
	// The top line is the highest a cue can sit, so a percent near the top stops there.
	const highest = Math.max(0, Math.floor(pictureHeight / linePx) - 1);
	const steps = Math.round(((percent / 100) * pictureHeight) / linePx);
	return -1 - Math.min(Math.max(0, steps), highest);
}

// The color of the box behind a style's text, its own or black.
export function boxColorOf(style: SubtitleStyle): string {
	return style.boxColor ?? DEFAULT_SUBTITLE_BOX_COLOR;
}

// How solid the box behind a style's text is, in percent.
export function boxOpacityOf(style: SubtitleStyle): number {
	return style.boxOpacity ?? DEFAULT_SUBTITLE_BOX_OPACITY;
}

// The CSS color of the box behind a style's text, see-through unless the background is the box.
export function boxBackground(style: SubtitleStyle): string {
	if (style.background !== "box") return "transparent";
	const hex = boxColorOf(style);
	const channel = (start: number) =>
		parseInt(hex.slice(start, start + 2), 16);
	return `rgba(${channel(1)}, ${channel(3)}, ${channel(5)}, ${boxOpacityOf(style) / 100})`;
}

export const SUBTITLE_BOX_COLORS: Array<{ value: string; label: string }> = [
	{ value: "#000000", label: "Black" },
	{ value: "#404040", label: "Dark gray" },
	{ value: "#ffffff", label: "White" },
	{ value: "#ffff00", label: "Yellow" },
	{ value: "#0000ff", label: "Blue" },
	{ value: "#ff0000", label: "Red" },
];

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
	const font = fontOf(style);
	const declarations = [
		`color: ${style.color}`,
		`font-size: ${viewportShare(style.size, style.sizePercent)}vh`,
		`line-height: ${CUE_LINE_HEIGHT}`,
		...(font.value !== "default" ? [`font-family: ${font.family}`] : []),
		`background-color: ${boxBackground(style)}`,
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
	const font = fontOf(style);
	return {
		color: style.color,
		fontSize:
			(viewportShare(style.size, style.sizePercent) * frameHeight) / 100,
		lineHeight: CUE_LINE_HEIGHT,
		backgroundColor: boxBackground(style),
		textShadow: style.background === "shadow" ? OUTLINE_SHADOW : "none",
		fontFamily: font.family,
	};
}

// Distance of a cue's bottom edge from the frame's bottom, as a share of the frame height.
// A position percent, when set, places it in place of the position preset.
export function cuePreviewBottomShare(
	position: SubtitlePosition,
	positionPercent?: number | null,
): number {
	if (typeof positionPercent === "number")
		return Math.max(positionPercent / 100, 0.02);
	return position === "raised" ? 0.2 : 0.06;
}

// Percent of the picture width where centered text sits.
export const SUBTITLE_CENTER_PERCENT = 50;

// Where the center of a style's text sits across the picture, the middle when it has none.
export function horizontalPercentOf(style: SubtitleStyle): number {
	return typeof style.horizontalPercent === "number"
		? style.horizontalPercent
		: SUBTITLE_CENTER_PERCENT;
}

// The position percent a slider starts at for a style, from its preset when it has none.
export function positionPercentOf(style: SubtitleStyle): number {
	if (typeof style.positionPercent === "number") return style.positionPercent;
	return Math.round(cuePreviewBottomShare(style.position) * 100);
}
