import { AxiosError, AxiosHeaders } from "axios";
import { describe, expect, test, vi } from "vitest";
import type {
	PlaybackSession,
	PlaybackSubtitleTrack,
} from "@/lib/api/playback";
import {
	matchSubtitle,
	openWithSubtitle,
	subtitleChoiceOf,
} from "@/lib/playback/subtitleChoice";

function track(
	index: number,
	language: string,
	overrides: Partial<PlaybackSubtitleTrack> = {},
): PlaybackSubtitleTrack {
	return {
		index,
		language,
		title: null,
		codec: "subrip",
		forced: false,
		default: false,
		external: false,
		url: `/subs/${index}.vtt`,
		...overrides,
	};
}

function session(
	fileId: number,
	tracks: PlaybackSubtitleTrack[],
	selected: number | null = null,
) {
	return {
		playSessionId: `file-${fileId}`,
		fileId,
		subtitleTracks: tracks,
		selectedSubtitleIndex: selected,
	} as unknown as PlaybackSession;
}

const image = { codec: "dvd_subtitle", url: null, format: "vobsub" } as const;

describe("the subtitle choice across streams", () => {
	test("the same file gets the track by its index, and off is sent as null", async () => {
		const english = track(3, "eng");
		const first = session(1, [english]);
		const open = vi.fn(async (index?: number | null) =>
			session(1, [english], index ?? null),
		);
		const shown = await openWithSubtitle(
			open,
			vi.fn(),
			subtitleChoiceOf(first, english),
			1,
		);
		expect(open).toHaveBeenLastCalledWith(3);
		expect(shown.drawnIndex).toBe(3);

		const off = await openWithSubtitle(
			open,
			vi.fn(),
			subtitleChoiceOf(first, null),
			2,
		);
		expect(open).toHaveBeenLastCalledWith(null);
		expect(off.drawnIndex).toBeNull();
	});

	test("another file finds the track of the same language and kind", async () => {
		const forced = track(4, "eng", { forced: true });
		const choice = subtitleChoiceOf(session(1, []), track(2, "eng"));
		const tracks = [track(2, "fre"), forced, track(7, "eng")];
		expect(matchSubtitle(choice, tracks, 9)?.index).toBe(7);
		const open = vi.fn(async (_index?: number | null) =>
			session(9, tracks),
		);
		const shown = await openWithSubtitle(open, vi.fn(), choice, 9);
		expect(open).toHaveBeenCalledTimes(1);
		expect(open.mock.calls[0][0]).toBeUndefined();
		expect(shown.drawnIndex).toBe(7);
		expect(shown.choice).toMatchObject({ fileId: 9, track: { index: 7 } });
	});

	test("a track the server draws opens the stream again with it", async () => {
		const drawn = track(6, "eng", image);
		const choice = subtitleChoiceOf(session(1, []), track(2, "eng", image));
		const discard = vi.fn();
		const open = vi.fn(async (index?: number | null) =>
			session(9, [drawn], index ?? null),
		);
		const shown = await openWithSubtitle(open, discard, choice, 9);
		expect(discard).toHaveBeenCalledTimes(1);
		expect(open).toHaveBeenLastCalledWith(6);
		expect(shown.session.selectedSubtitleIndex).toBe(6);
		expect(shown.drawnIndex).toBeNull();
	});

	test("a track the file no longer has does not stop playback", async () => {
		const refused = new AxiosError(
			"no",
			"ERR_BAD_REQUEST",
			undefined,
			null,
			{
				status: 400,
				statusText: "",
				headers: {},
				config: { headers: new AxiosHeaders() },
				data: {},
			},
		);
		const open = vi
			.fn<(index?: number | null) => Promise<PlaybackSession>>()
			.mockRejectedValueOnce(refused)
			.mockResolvedValueOnce(session(1, []));
		const shown = await openWithSubtitle(
			open,
			vi.fn(),
			subtitleChoiceOf(session(1, []), track(3, "eng")),
			1,
		);
		expect(open).toHaveBeenCalledTimes(2);
		expect(shown.drawnIndex).toBeNull();
	});
});
