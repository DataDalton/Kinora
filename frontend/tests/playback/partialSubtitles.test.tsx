import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import type {
	PlaybackSession,
	PlaybackSubtitleTrack,
} from "@/lib/api/playback";
import {
	nextReadableBytes,
	PARTIAL_STATUS_MS,
	SUBTITLE_REREAD_BYTES,
	usePartialPlayback,
	usePartialSwitch,
} from "@/components/player/usePartialPlayback";
import { withReadableBytes } from "@/lib/playback/subtitles/tracks";

vi.mock("@/lib/api", () => {
	const client = { get: vi.fn(), post: vi.fn() };
	return { default: client, api: client };
});

const MIB = 1024 * 1024;

function track(
	overrides: Partial<PlaybackSubtitleTrack>,
): PlaybackSubtitleTrack {
	return {
		index: 2,
		language: "eng",
		title: null,
		codec: "subrip",
		forced: false,
		default: false,
		external: false,
		format: "text",
		url: "/stream/s/subs/2.vtt?t=tok&r=100",
		vttUrl: "/stream/s/subs/2.vtt?t=tok&r=100",
		...overrides,
	} as PlaybackSubtitleTrack;
}

describe("subtitles inside a downloading file", () => {
	test("are read again once enough more of the file arrived", () => {
		const size = 100 * MIB;
		expect(nextReadableBytes(10 * MIB, 20 * MIB, size)).toBe(10 * MIB);
		expect(
			nextReadableBytes(10 * MIB, 10 * MIB + SUBTITLE_REREAD_BYTES, size),
		).toBe(10 * MIB + SUBTITLE_REREAD_BYTES);
		expect(nextReadableBytes(10 * MIB, null, size)).toBe(10 * MIB);
		expect(nextReadableBytes(10 * MIB, 5 * MIB, size)).toBe(10 * MIB);
	});

	test("a large file steps by a share of its size and a complete file reads it all", () => {
		const size = 16_000 * MIB;
		expect(nextReadableBytes(0, 900 * MIB, size)).toBe(0);
		expect(nextReadableBytes(0, 1000 * MIB, size)).toBe(1000 * MIB);
		expect(nextReadableBytes(15_990 * MIB, size, size)).toBe(size);
	});

	test("only links of tracks inside the file move", () => {
		const inside = track({});
		const beside = track({
			index: 10000,
			external: true,
			url: "/stream/s/subs/10000.vtt?t=tok",
			vttUrl: "/stream/s/subs/10000.vtt?t=tok",
		});
		const library = track({
			index: 3,
			url: "/stream/s/subs/3.vtt?t=tok",
			vttUrl: "/stream/s/subs/3.vtt?t=tok",
		});
		const moved = withReadableBytes([inside, beside, library], 5000);
		expect(moved[0].url).toBe("/stream/s/subs/2.vtt?t=tok&r=5000");
		expect(moved[0].vttUrl).toBe("/stream/s/subs/2.vtt?t=tok&r=5000");
		expect(moved[1]).toBe(beside);
		expect(moved[2]).toBe(library);
		expect(withReadableBytes([inside], null)[0]).toBe(inside);
	});
});

describe("the partial session check", () => {
	beforeEach(() => vi.useFakeTimers());
	afterEach(() => vi.useRealTimers());

	test("passes on readable bytes until the import finished", async () => {
		const get = vi.mocked(api.get);
		get.mockResolvedValueOnce({
			data: {
				imported: false,
				status: "downloading",
				progress: 0.4,
				subtitleBytes: 4096,
			},
		});
		get.mockResolvedValueOnce({
			data: {
				imported: true,
				status: "completed",
				progress: null,
				subtitleBytes: null,
			},
		});
		const onImported = vi.fn();
		const onBytes = vi.fn();
		const session = {
			playSessionId: "p1",
			partial: { size: 9000 },
		} as unknown as PlaybackSession;
		renderHook(() => {
			const partial = usePartialPlayback(true);
			usePartialSwitch(partial, session, onImported, onBytes);
		});
		await act(async () => {
			await vi.advanceTimersByTimeAsync(PARTIAL_STATUS_MS);
		});
		expect(onBytes).toHaveBeenCalledWith(4096);
		expect(onImported).not.toHaveBeenCalled();
		await act(async () => {
			await vi.advanceTimersByTimeAsync(PARTIAL_STATUS_MS);
		});
		expect(onImported).toHaveBeenCalledTimes(1);
		expect(onBytes).toHaveBeenCalledTimes(1);
	});
});
