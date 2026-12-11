import { afterEach, describe, expect, test, vi } from "vitest";
import {
	clearVideoQueue,
	queuedNext,
	setVideoQueue,
} from "@/lib/playback/videoQueue";

const ITEMS = [
	{ mediaType: "movie" as const, mediaId: 1, title: "First" },
	{ mediaType: "episode" as const, mediaId: 7, title: "S1E2" },
	{ mediaType: "movie" as const, mediaId: 3, title: "Third" },
];

describe("video queue", () => {
	afterEach(() => {
		clearVideoQueue();
		vi.useRealTimers();
	});

	test("returns the video after the current one and nothing after the last", () => {
		setVideoQueue(ITEMS);
		expect(queuedNext("movie", 1)?.title).toBe("S1E2");
		expect(queuedNext("episode", 7)?.title).toBe("Third");
		expect(queuedNext("movie", 3)).toBeNull();
	});

	test("ignores a video that is not in the queue", () => {
		setVideoQueue(ITEMS);
		expect(queuedNext("episode", 1)).toBeNull();
		expect(queuedNext("movie", 99)).toBeNull();
	});

	test("a list of one clears the queue", () => {
		setVideoQueue(ITEMS);
		setVideoQueue([ITEMS[0]]);
		expect(queuedNext("movie", 1)).toBeNull();
	});

	test("an old queue is ignored", () => {
		vi.useFakeTimers();
		vi.setSystemTime(new Date("2026-12-01T10:00:00Z"));
		setVideoQueue(ITEMS);
		vi.setSystemTime(new Date("2026-12-02T10:00:00Z"));
		expect(queuedNext("movie", 1)).toBeNull();
	});
});
