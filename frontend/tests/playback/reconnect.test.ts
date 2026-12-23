import { afterEach, beforeEach, expect, test, vi } from "vitest";
import {
	RECONNECT_ANSWERED_ATTEMPTS,
	RECONNECT_GIVE_UP_MS,
	StreamReconnect,
} from "@/lib/playback/reconnect";
import { mediaPosition } from "@/lib/playback/sessionReporter";

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

test("a server that starts up again may fail a few requests first", () => {
	const reconnect = new StreamReconnect(() => {});
	for (let i = 0; i < 6; i += 1) {
		expect(reconnect.schedule(false)).toBe(true);
		vi.advanceTimersByTime(10_000);
	}
	for (let i = 0; i < RECONNECT_ANSWERED_ATTEMPTS; i += 1)
		expect(reconnect.schedule(true)).toBe(true);
	expect(reconnect.schedule(true)).toBe(false);
	expect(reconnect.failing).toBe(false);
});

test("an unreachable server is given up on after a while", () => {
	const reconnect = new StreamReconnect(() => {});
	expect(reconnect.schedule(false)).toBe(true);
	vi.advanceTimersByTime(RECONNECT_GIVE_UP_MS);
	expect(reconnect.schedule(false)).toBe(false);
});

test("a video that has not loaded yet is still at its start position", () => {
	const media = document.createElement("video");
	const at = (currentTime: number, readyState: number) => {
		Object.defineProperty(media, "currentTime", {
			configurable: true,
			value: currentTime,
		});
		Object.defineProperty(media, "readyState", {
			configurable: true,
			value: readyState,
		});
		return mediaPosition(media, 600);
	};
	expect(at(0, 0)).toBe(600);
	expect(at(Number.NaN, 0)).toBe(600);
	expect(at(0, 4)).toBe(0);
	expect(at(42, 0)).toBe(42);
});
