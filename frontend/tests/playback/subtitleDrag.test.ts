import { describe, expect, test } from "vitest";
import { normalizeSubtitleStyle } from "@/lib/api/subtitles";
import { hasNamedChapters } from "@/lib/playback/chapters";
import { boxBackground } from "@/lib/playback/subtitles/style";
import { horizontalCueBox } from "@/lib/playback/subtitles/cueTiming";
import {
	cueBottomPx,
	draggedHorizontal,
	draggedPercent,
	inSubtitleBand,
} from "@/lib/playback/subtitles/drag";

const box = { left: 0, top: 0, width: 1000, height: 500 };

describe("subtitle drag area", () => {
	test("covers the lines above the cue's bottom edge in the middle of the picture", () => {
		expect(inSubtitleBand({ x: 500, y: 440 }, box, 30, 25)).toBe(true);
		expect(inSubtitleBand({ x: 500, y: 300 }, box, 30, 25)).toBe(false);
		expect(inSubtitleBand({ x: 50, y: 440 }, box, 30, 25)).toBe(false);
	});

	test("follows the cue above the controls while they show", () => {
		expect(cueBottomPx(6, 500, 0)).toBe(30);
		expect(cueBottomPx(6, 500, 96)).toBe(96);
	});

	test("is empty for a picture without a size", () => {
		expect(
			inSubtitleBand(
				{ x: 0, y: 0 },
				{ left: 0, top: 0, width: 0, height: 0 },
				0,
				25,
			),
		).toBe(false);
	});
});

describe("dragged subtitle position", () => {
	test("moves by the share of the picture height the pointer travelled", () => {
		expect(draggedPercent(6, 100, 500, 100)).toBe(26);
		expect(draggedPercent(26, -50, 500, 100)).toBe(16);
	});

	test("stays between the bottom and the top", () => {
		expect(draggedPercent(6, -400, 500, 100)).toBe(0);
		expect(draggedPercent(90, 400, 500, 100)).toBe(100);
	});
});

describe("dragged subtitle place across the picture", () => {
	test("moves by the share of the picture width the pointer travelled", () => {
		expect(draggedHorizontal(50, 200, 1000, 100)).toBe(70);
		expect(draggedHorizontal(70, -400, 1000, 100)).toBe(30);
	});

	test("centers again near the middle and stops at the edges", () => {
		expect(draggedHorizontal(70, -190, 1000, 100)).toBeNull();
		expect(draggedHorizontal(50, 5, 1000, 100)).toBeNull();
		expect(draggedHorizontal(30, -900, 1000, 100)).toBe(0);
		expect(draggedHorizontal(70, 900, 1000, 100)).toBe(100);
	});

	test("the drag area follows text moved to a side", () => {
		expect(inSubtitleBand({ x: 50, y: 440 }, box, 30, 25, 20)).toBe(true);
		expect(inSubtitleBand({ x: 950, y: 440 }, box, 30, 25, 20)).toBe(false);
	});
});

describe("cue box across the picture", () => {
	test("is as wide as the text and centered where asked", () => {
		expect(horizontalCueBox(30, 0.4)).toEqual({ size: 40, position: 30 });
	});

	test("moves inward when the text would cross an edge", () => {
		expect(horizontalCueBox(5, 0.4)).toEqual({ size: 40, position: 20 });
		expect(horizontalCueBox(100, 0.4)).toEqual({ size: 40, position: 80 });
		expect(horizontalCueBox(10, 1)).toEqual({ size: 100, position: 50 });
	});
});

describe("named chapters", () => {
	const chapter = (title: string | null) => ({ start: 0, end: 1, title });

	test("numbered or untitled chapters are not names", () => {
		expect(
			hasNamedChapters([
				chapter("Chapter 01"),
				chapter("02"),
				chapter(null),
			]),
		).toBe(false);
	});

	test("one titled chapter is enough", () => {
		expect(
			hasNamedChapters([chapter("Chapter 01"), chapter("The Heist")]),
		).toBe(true);
	});
});

describe("subtitle box", () => {
	test("is black and mostly solid unless the style says otherwise", () => {
		const style = normalizeSubtitleStyle({ background: "box" });
		expect(boxBackground(style)).toBe("rgba(0, 0, 0, 0.75)");
	});

	test("draws in its own color and opacity", () => {
		const style = normalizeSubtitleStyle({
			background: "box",
			boxColor: "#FFFF00",
			boxOpacity: 40,
		});
		expect(boxBackground(style)).toBe("rgba(255, 255, 0, 0.4)");
	});

	test("is see-through for the other backgrounds", () => {
		const style = normalizeSubtitleStyle({
			background: "shadow",
			boxColor: "#ff0000",
		});
		expect(boxBackground(style)).toBe("transparent");
	});
});
