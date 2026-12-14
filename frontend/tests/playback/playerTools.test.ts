import { describe, expect, test, vi } from "vitest";
import {
	FALLBACK_FRAME_RATE,
	frameRateOf,
	frameStepTarget,
	stepFrame,
} from "@/lib/playback/frameStep";
import {
	crossfadeGains,
	nextIndexOf,
	restoreOrder,
	shuffleAfter,
	shuffleFrom,
} from "@/lib/playback/musicQueue";
import { aspectStyle, pictureFilter } from "@/lib/playback/picture";
import { DEFAULT_PICTURE_SETTINGS } from "@/lib/api/playerSettings";
import { PLAYBACK_SPEEDS } from "@/lib/playback/labels";
import { normalizeSubtitleStyle } from "@/lib/api/subtitles";
import {
	cueFontPixels,
	cueLineForPercent,
	cuePreviewStyle,
	cueStyleRules,
	positionPercentOf,
	presetSizePercent,
	sizePercentOf,
} from "@/lib/playback/subtitles/style";

describe("frame step", () => {
	test("aims for the middle of the next and previous frame", () => {
		expect(frameStepTarget(0, 1, 24)).toBeCloseTo(1.5 / 24, 9);
		expect(frameStepTarget(10, 1, 25)).toBeCloseTo(251.5 / 25, 9);
		expect(frameStepTarget(10, -1, 25)).toBeCloseTo(249.5 / 25, 9);
	});

	test("repeated steps advance one frame each", () => {
		let position = 5;
		const rate = 23.976;
		const frames: number[] = [];
		for (let step = 0; step < 4; step++) {
			position = frameStepTarget(position, 1, rate);
			frames.push(Math.floor(position * rate));
		}
		expect(frames).toEqual(frames.map((_, index) => frames[0] + index));
	});

	test("stays inside the title", () => {
		expect(frameStepTarget(0, -1, 24)).toBe(0);
		expect(frameStepTarget(59.99, 1, 24, 60)).toBe(60);
	});

	test("an unknown rate uses the fallback", () => {
		expect(frameRateOf(undefined)).toBe(FALLBACK_FRAME_RATE);
		expect(frameRateOf(0)).toBe(FALLBACK_FRAME_RATE);
		expect(frameRateOf(50)).toBe(50);
		expect(frameStepTarget(1, 1, Number.NaN)).toBeCloseTo(25.5 / 24, 9);
	});

	function pausedVideo(paused = true) {
		const video = document.createElement("video");
		Object.defineProperty(video, "paused", { value: paused });
		Object.defineProperty(video, "duration", { value: 100 });
		let time = 2;
		Object.defineProperty(video, "currentTime", {
			get: () => time,
			set: (value: number) => {
				time = value;
			},
		});
		return video;
	}

	test("does nothing while the video plays", () => {
		const video = pausedVideo(false);
		expect(stepFrame(video, 1, 24)).toBe(false);
		expect(video.currentTime).toBe(2);
	});

	test("seeks a paused video and reports the frame shown", () => {
		const video = pausedVideo();
		const shown = vi.fn();
		expect(stepFrame(video, 1, 24, shown)).toBe(true);
		expect(video.currentTime).toBeCloseTo(49.5 / 24, 9);
		expect(shown).toHaveBeenCalledWith(video.currentTime);
	});

	test("uses the frame callback where the browser has one", () => {
		const video = pausedVideo();
		let callback:
			| ((now: number, meta: { mediaTime: number }) => void)
			| null = null;
		Object.assign(video, {
			requestVideoFrameCallback: (
				next: (now: number, meta: { mediaTime: number }) => void,
			) => {
				callback = next;
				return 1;
			},
		});
		const shown = vi.fn();
		stepFrame(video, -1, 24, shown);
		expect(shown).not.toHaveBeenCalled();
		callback!(0, { mediaTime: 1.9 });
		expect(shown).toHaveBeenCalledWith(1.9);
	});
});

describe("music queue", () => {
	const tracks = [1, 2, 3, 4, 5].map((id) => ({ id }));

	test("repeat decides what follows the last track", () => {
		expect(nextIndexOf(1, 5, "off")).toBe(2);
		expect(nextIndexOf(4, 5, "off")).toBeNull();
		expect(nextIndexOf(4, 5, "all")).toBe(0);
		expect(nextIndexOf(1, 5, "one")).toBeNull();
		expect(nextIndexOf(0, 0, "all")).toBeNull();
	});

	test("shuffle starts with the chosen track and keeps every track", () => {
		const order = shuffleFrom(tracks, 2, () => 0.3);
		expect(order[0].id).toBe(3);
		expect(order.map((track) => track.id).sort()).toEqual([1, 2, 3, 4, 5]);
	});

	test("turning shuffle on and off keeps the playing track in place", () => {
		const shuffled = shuffleAfter(tracks, 1, () => 0);
		expect(shuffled.slice(0, 2)).toEqual(tracks.slice(0, 2));
		expect(shuffled).toHaveLength(5);
		const mixed = [tracks[3], tracks[0], tracks[4], tracks[1], tracks[2]];
		const restored = restoreOrder(mixed, 1, tracks);
		expect(restored.map((track) => track.id)).toEqual([4, 1, 2, 3, 5]);
	});

	test("a crossfade keeps the combined power", () => {
		for (const progress of [0, 0.25, 0.5, 1]) {
			const { incoming, outgoing } = crossfadeGains(progress);
			expect(incoming ** 2 + outgoing ** 2).toBeCloseTo(1, 9);
		}
		expect(crossfadeGains(0)).toEqual({ incoming: 0, outgoing: 1 });
	});
});

describe("picture", () => {
	test("filters only what moved from the defaults", () => {
		expect(pictureFilter(DEFAULT_PICTURE_SETTINGS)).toBeUndefined();
		expect(
			pictureFilter({
				...DEFAULT_PICTURE_SETTINGS,
				brightness: 20,
				saturation: -100,
			}),
		).toBe("brightness(1.2) saturate(0)");
	});

	test("aspect modes size the video element", () => {
		expect(aspectStyle("fit", 1600, 900).objectFit).toBe("contain");
		expect(aspectStyle("fill", 1600, 900).objectFit).toBe("cover");
		expect(aspectStyle("zoom", 1600, 900).transform).toBe("scale(1.333)");
		expect(aspectStyle("stretch", 1600, 900).objectFit).toBe("fill");
		expect(aspectStyle("4:3", 1600, 900).box).toEqual({
			left: 200,
			top: 0,
			width: 1200,
			height: 900,
		});
		const wide = aspectStyle("21:9", 1600, 900).box!;
		expect(wide.width).toBe(1600);
		expect(wide.height).toBeCloseTo(1600 / (21 / 9), 6);
	});
});

test("speeds run from a quarter to three times in quarter steps", () => {
	expect(PLAYBACK_SPEEDS[0]).toBe(0.25);
	expect(PLAYBACK_SPEEDS.at(-1)).toBe(3);
	expect(PLAYBACK_SPEEDS).toHaveLength(12);
	expect(PLAYBACK_SPEEDS).toContain(1);
	expect(PLAYBACK_SPEEDS).toContain(2);
});

describe("subtitle font, size and position", () => {
	test("stored keys are kept in range and nulls stay null", () => {
		const style = normalizeSubtitleStyle({
			size: "large",
			font: "rounded",
			sizePercent: 900,
			positionPercent: null,
		});
		expect(style.font).toBe("rounded");
		expect(style.sizePercent).toBe(300);
		expect(style.positionPercent).toBeNull();
		const older = normalizeSubtitleStyle({ size: "small", font: "comic" });
		expect(older.font).toBeUndefined();
		expect("sizePercent" in older).toBe(false);
	});

	test("a size percent replaces the preset, counted from the medium size", () => {
		expect(presetSizePercent("medium")).toBe(100);
		expect(presetSizePercent("small")).toBe(75);
		const preset = normalizeSubtitleStyle({ size: "large" });
		expect(sizePercentOf(preset)).toBe(130);
		expect(cueFontPixels("large", 1000, 200)).toBe(
			cueFontPixels("medium", 1000) * 2,
		);
		expect(cueFontPixels("large", 1000, null)).toBe(
			cueFontPixels("large", 1000),
		);
	});

	test("fonts other than the default name a family", () => {
		const serif = normalizeSubtitleStyle({ font: "serif" });
		expect(cueStyleRules(serif)).toContain("font-family: Georgia");
		expect(cueStyleRules(normalizeSubtitleStyle({}))).not.toContain(
			"font-family",
		);
		expect(cuePreviewStyle(serif, 100).fontFamily).toContain("serif");
	});

	test("a position percent picks the cue line and stops at the top", () => {
		expect(positionPercentOf(normalizeSubtitleStyle({}))).toBe(6);
		expect(
			positionPercentOf(normalizeSubtitleStyle({ positionPercent: 40 })),
		).toBe(40);
		expect(cueLineForPercent(0, 1000, 50)).toBe(-1);
		expect(cueLineForPercent(50, 1000, 50)).toBe(-11);
		expect(cueLineForPercent(100, 1000, 50)).toBe(-20);
	});
});
