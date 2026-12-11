import { describe, expect, test } from "vitest";
import type { PlaybackSubtitleTrack } from "@/lib/api/playback";
import {
	DEFAULT_SUBTITLE_STYLE,
	normalizeSubtitleStyle,
	normalizeSyncJob,
} from "@/lib/api/subtitles";
import {
	adjustCues,
	clearedLine,
	cueLineCounter,
} from "@/lib/playback/subtitles/cueTiming";
import { clampOffset, formatOffset } from "@/lib/playback/subtitles/offset";
import {
	cueFontPixels,
	cueStyleRules,
	RAISED_CUE_LINE,
} from "@/lib/playback/subtitles/style";
import {
	groupTrackNames,
	groupTracksByLanguage,
	isClientRendered,
	mergeTracks,
	renderModeFor,
	subtitleFormatName,
	trackBadges,
	trackName,
} from "@/lib/playback/subtitles/tracks";

function track(
	overrides: Partial<PlaybackSubtitleTrack>,
): PlaybackSubtitleTrack {
	return {
		index: 1,
		language: "eng",
		title: null,
		codec: "subrip",
		forced: false,
		default: false,
		external: false,
		url: null,
		...overrides,
	};
}

describe("subtitle tracks", () => {
	test("render modes follow the links a track carries", () => {
		expect(renderModeFor(track({ url: "/a.vtt" }))).toBe("vtt");
		expect(renderModeFor(track({ vttUrl: "/a.vtt", url: null }))).toBe(
			"vtt",
		);
		expect(
			renderModeFor(
				track({ url: "/a.vtt", assUrl: "/a.ass", format: "ass" }),
			),
		).toBe("ass");
		expect(renderModeFor(track({ supUrl: "/a.sup", format: "pgs" }))).toBe(
			"pgs",
		);
		expect(renderModeFor(track({ format: "vobsub" }))).toBe("burn");
		expect(isClientRendered(track({ format: "vobsub" }))).toBe(false);
		expect(isClientRendered(track({ supUrl: "/a.sup" }))).toBe(true);
	});

	test("badges name forced, SDH, synced and drawing method", () => {
		expect(
			trackBadges(
				track({
					forced: true,
					hearingImpaired: true,
					url: "/a.vtt",
					external: true,
				}),
			),
		).toEqual(["Forced", "SDH", "External"]);
		expect(
			trackBadges(track({ title: "English SDH", url: "/a.vtt" })),
		).toEqual(["SDH"]);
		expect(
			trackBadges(track({ title: "English synced", url: "/a.vtt" })),
		).toEqual(["Synced"]);
		expect(trackBadges(track({ supUrl: "/a.sup" }))).toEqual(["Picture"]);
		expect(trackBadges(track({ assUrl: "/a.ass" }))).toEqual(["Styled"]);
		expect(trackBadges(track({}))).toEqual(["Drawn by the server"]);
	});

	test("tracks group by language with unknown languages last", () => {
		const groups = groupTracksByLanguage([
			track({ index: 1, language: "und" }),
			track({ index: 2, language: "jpn" }),
			track({ index: 3, language: "eng" }),
			track({ index: 4, language: "jpn", forced: true }),
			track({ index: 5, language: null }),
		]);
		expect(groups.map((group) => group.label)).toEqual([
			"Japanese",
			"English",
			"Other",
		]);
		expect(groups[0].tracks.map((entry) => entry.index)).toEqual([2, 4]);
		expect(groups[2].tracks.map((entry) => entry.index)).toEqual([1, 5]);
	});

	test("track names prefer the title, then the language, never the codec", () => {
		expect(trackName(track({ title: "Signs and songs" }), 0)).toBe(
			"Signs and songs",
		);
		expect(trackName(track({ title: "English" }), 0)).toBe("English");
		expect(trackName(track({ title: "SubRip" }), 0)).toBe("English");
		expect(
			trackName(track({ title: "SDH", hearingImpaired: true }), 0),
		).toBe("English SDH");
		expect(trackName(track({}), 0)).toBe("English");
		expect(
			trackName(track({ forced: true, hearingImpaired: true }), 0),
		).toBe("English Forced SDH");
		expect(trackName(track({ language: null }), 2)).toBe("Track 3");
	});

	test("tracks that would read the same are numbered", () => {
		expect(
			groupTrackNames([
				track({ index: 1 }),
				track({ index: 2, forced: true }),
				track({ index: 3 }),
			]),
		).toEqual(["English", "English Forced", "English 2"]);
	});

	test("the format shows as a short name from the codec", () => {
		expect(subtitleFormatName(track({}))).toBe("SRT");
		expect(subtitleFormatName(track({ codec: "hdmv_pgs_subtitle" }))).toBe(
			"PGS",
		);
		expect(subtitleFormatName(track({ codec: "dvd_subtitle" }))).toBe(
			"VobSub",
		);
		expect(subtitleFormatName(track({ codec: null, format: "ass" }))).toBe(
			"ASS",
		);
		expect(subtitleFormatName(track({ codec: null }))).toBeNull();
	});

	test("the default flag shows as a badge", () => {
		expect(trackBadges(track({ default: true, url: "/a.vtt" }))).toEqual([
			"Default",
		]);
	});

	test("added tracks replace and extend the session tracks", () => {
		const merged = mergeTracks(
			[track({ index: 1 }), track({ index: 2 })],
			[track({ index: 2, title: "new" }), track({ index: 9 })],
		);
		expect(merged.map((entry) => [entry.index, entry.title])).toEqual([
			[1, null],
			[2, "new"],
			[9, null],
		]);
	});
});

describe("subtitle delay", () => {
	test("delays round to the step and stay inside the limits", () => {
		expect(clampOffset(1234)).toBe(1250);
		expect(clampOffset(-20)).toBe(0);
		expect(Object.is(clampOffset(-20), -0)).toBe(false);
		expect(clampOffset(50_000)).toBe(10_000);
		expect(clampOffset(-50_000)).toBe(-10_000);
		expect(clampOffset(Number.NaN)).toBe(0);
	});

	test("delays print as signed seconds", () => {
		expect(formatOffset(0)).toBe("0.00 s");
		expect(formatOffset(250)).toBe("+0.25 s");
		expect(formatOffset(-1500)).toBe("-1.50 s");
	});
});

describe("cue adjustment", () => {
	function fakeTrack(cues: Array<Record<string, unknown>>) {
		return { cues } as unknown as TextTrack;
	}

	test("shifts from the original times every time and places cues", () => {
		const cue = { startTime: 10, endTime: 12, line: "auto" };
		const textTrack = fakeTrack([cue]);
		expect(adjustCues(textTrack, { offsetSeconds: 1.5, line: null })).toBe(
			1,
		);
		expect(cue).toMatchObject({
			startTime: 11.5,
			endTime: 13.5,
			line: "auto",
		});
		adjustCues(textTrack, { offsetSeconds: -2, line: RAISED_CUE_LINE });
		expect(cue).toMatchObject({
			startTime: 8,
			endTime: 10,
			line: RAISED_CUE_LINE,
		});
		adjustCues(textTrack, { offsetSeconds: 0, line: null });
		expect(cue).toMatchObject({ startTime: 10, endTime: 12, line: "auto" });
	});

	test("never moves a cue before zero and skips unloaded tracks", () => {
		const cue = { startTime: 1, endTime: 2, line: -1 };
		adjustCues(fakeTrack([cue]), { offsetSeconds: -5, line: null });
		expect(cue).toMatchObject({ startTime: 0, endTime: 0 });
		expect(
			adjustCues({ cues: null } as unknown as TextTrack, {
				offsetSeconds: 1,
				line: null,
			}),
		).toBe(0);
	});
});

describe("cues above the controls", () => {
	function fakeTrack(cues: Array<Record<string, unknown>>) {
		return { cues } as unknown as TextTrack;
	}
	const oneLine = () => 1;
	// Wrapped controls on a phone, with a line step of 42 pixels.
	const phone = { bottomPx: 150, linePx: 42, lineCount: oneLine };

	test("bottom cues move up past the controls by whole lines", () => {
		// 150 pixels take four steps, and the cue's own line one more.
		expect(clearedLine("auto", "Hello", phone)).toBe(-5);
		expect(clearedLine(-1, "Hello", phone)).toBe(-5);
		const twoLines = { ...phone, lineCount: () => 2 };
		expect(clearedLine("auto", "Hello\nthere", twoLines)).toBe(-6);
	});

	test("a cue already higher, a top cue and no controls keep their line", () => {
		expect(clearedLine(-9, "Hello", phone)).toBe(-9);
		expect(clearedLine(0, "Hello", phone)).toBe(0);
		expect(clearedLine(3, "Hello", phone)).toBe(3);
		expect(clearedLine("auto", "Hello", { ...phone, bottomPx: 0 })).toBe(
			"auto",
		);
	});

	test("raised cues still sit at least at their raised line", () => {
		const low = { bottomPx: 20, linePx: 72, lineCount: oneLine };
		expect(clearedLine(RAISED_CUE_LINE, "Hello", low)).toBe(
			RAISED_CUE_LINE,
		);
		expect(clearedLine(RAISED_CUE_LINE, "Hello", phone)).toBe(-5);
	});

	test("adjusting lifts snapped cues and returns them once the controls hide", () => {
		const bottom = { startTime: 1, endTime: 2, line: "auto", text: "A" };
		const top = { startTime: 1, endTime: 2, line: 0, text: "B" };
		const percent = {
			startTime: 1,
			endTime: 2,
			line: 90,
			snapToLines: false,
			text: "C",
		};
		const textTrack = fakeTrack([bottom, top, percent]);
		adjustCues(textTrack, {
			offsetSeconds: 0,
			line: null,
			clearance: phone,
		});
		expect([bottom.line, top.line, percent.line]).toEqual([-5, 0, 90]);
		adjustCues(textTrack, {
			offsetSeconds: 0,
			line: null,
			clearance: null,
		});
		expect([bottom.line, top.line, percent.line]).toEqual(["auto", 0, 90]);
	});

	test("line counts include wrapped lines and ignore tags", () => {
		// Without a canvas each character is estimated at six tenths of the text size.
		const count = cueLineCounter(10, 100, "sans-serif");
		expect(count("short")).toBe(1);
		expect(count("<i>short</i>\n<v Ana>also short</v>")).toBe(2);
		expect(count("a line long enough to wrap twice over")).toBe(3);
	});

	test("cue text size follows the window height", () => {
		expect(cueFontPixels("medium", 1000)).toBe(40);
		expect(cueFontPixels("huge", 500)).toBeCloseTo(34);
	});
});

describe("subtitle style", () => {
	test("unknown values fall back to the defaults", () => {
		expect(normalizeSubtitleStyle(null)).toEqual(DEFAULT_SUBTITLE_STYLE);
		expect(
			normalizeSubtitleStyle({
				size: "giant",
				color: "red",
				background: "box",
				position: "raised",
			}),
		).toEqual({
			size: "medium",
			color: "#ffffff",
			background: "box",
			position: "raised",
		});
		expect(normalizeSubtitleStyle({ color: "#FFFF00" }).color).toBe(
			"#ffff00",
		);
	});

	test("cue rules carry the color, size and background", () => {
		const outline = cueStyleRules({
			size: "large",
			color: "#ffff00",
			background: "shadow",
			position: "bottom",
		});
		expect(outline).toContain("video[data-subtitle-target]::cue");
		expect(outline).toContain("color: #ffff00");
		expect(outline).toContain("font-size: 5.2vh");
		expect(outline).toContain("background-color: transparent");
		expect(outline).toMatch(/text-shadow: 0 0 4px #000/);
		const box = cueStyleRules({
			...DEFAULT_SUBTITLE_STYLE,
			background: "box",
		});
		expect(box).toContain("background-color: rgba(0, 0, 0, 0.75)");
		expect(box).toContain("text-shadow: none");
	});
});

describe("sync status", () => {
	test("reads states and progress in either scale", () => {
		expect(normalizeSyncJob({ status: "PENDING" }, "t1")).toEqual({
			taskId: "t1",
			state: "running",
			progress: null,
			track: null,
			error: null,
		});
		expect(
			normalizeSyncJob({ status: "running", progress: 40 }, "t1")
				.progress,
		).toBe(0.4);
		expect(
			normalizeSyncJob({ status: "running", progress: 0.25 }, "t1")
				.progress,
		).toBe(0.25);
		const done = normalizeSyncJob(
			{ taskId: "t2", status: "SUCCESS", track: { index: 9 } },
			"",
		);
		expect(done).toMatchObject({
			taskId: "t2",
			state: "done",
			progress: 1,
			track: { index: 9 },
		});
		expect(
			normalizeSyncJob({ status: "failure", error: "No audio" }, "t3"),
		).toMatchObject({ state: "failed", error: "No audio" });
	});
});
