import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import {
	PAUSED_REPORT_INTERVAL_MS,
	PROGRESS_INTERVAL_MS,
	startSessionReporting,
} from "@/lib/playback/sessionReporter";

const hlsOptions: Record<string, unknown>[] = [];

vi.mock("hls.js", () => {
	class FakeHls {
		static isSupported = () => true;
		static Events = { ERROR: "hlsError" };
		static ErrorTypes = {
			MEDIA_ERROR: "mediaError",
			NETWORK_ERROR: "networkError",
		};
		constructor(options: Record<string, unknown>) {
			hlsOptions.push(options);
		}
		on() {}
		loadSource() {}
		attachMedia() {}
		recoverMediaError() {}
		destroy() {}
	}
	return { default: FakeHls };
});

vi.mock("@/lib/api", () => {
	const client = {
		get: vi.fn(),
		post: vi.fn(),
		defaults: { baseURL: "/api/v1" },
	};
	return { default: client, api: client };
});

const post = vi.mocked(api.post);
const SESSION = { playSessionId: "s1", streamUrl: "/stream/s1/file?t=tok" };

function mediaWithPause() {
	const media = document.createElement("video");
	let paused = false;
	Object.defineProperty(media, "currentTime", {
		configurable: true,
		value: 12,
		writable: true,
	});
	Object.defineProperty(media, "paused", {
		configurable: true,
		get: () => paused,
	});
	return {
		media,
		setPaused: (value: boolean) => {
			paused = value;
		},
	};
}

function progressPosts() {
	return post.mock.calls.filter(([url]) => String(url).endsWith("/progress"))
		.length;
}

beforeEach(() => {
	post.mockReset();
	post.mockResolvedValue({ data: "" });
});

afterEach(() => {
	vi.useRealTimers();
});

describe("progress report cadence", () => {
	test("reports every interval while playing and rarely while paused", () => {
		vi.useFakeTimers();
		const { media, setPaused } = mediaWithPause();
		const reporter = startSessionReporting(media, SESSION);

		vi.advanceTimersByTime(PROGRESS_INTERVAL_MS * 3);
		expect(progressPosts()).toBe(3);

		setPaused(true);
		media.dispatchEvent(new Event("pause"));
		expect(progressPosts()).toBe(4);

		// Paused, the interval only keeps the session alive.
		vi.advanceTimersByTime(
			PAUSED_REPORT_INTERVAL_MS - PROGRESS_INTERVAL_MS,
		);
		expect(progressPosts()).toBe(4);
		vi.advanceTimersByTime(PROGRESS_INTERVAL_MS);
		expect(progressPosts()).toBe(5);

		setPaused(false);
		vi.advanceTimersByTime(PROGRESS_INTERVAL_MS);
		expect(progressPosts()).toBe(6);
		reporter.stop();
	});
});

describe("hls.js settings", () => {
	test("an HLS stream caps the forward buffer and frees played media", async () => {
		const { attachStream } = await import("@/lib/playback/attachStream");
		Object.defineProperty(window, "MediaSource", {
			configurable: true,
			value: class {},
		});
		const media = document.createElement("video");
		const detach = await attachStream(
			media,
			{ streamType: "hls", streamUrl: "/stream/s1/master.m3u8?t=tok" },
			{ startPosition: 30, onFatalError: () => {} },
		);
		expect(hlsOptions).toHaveLength(1);
		expect(hlsOptions[0]).toMatchObject({
			startPosition: 30,
			enableWorker: true,
			maxBufferLength: 4,
			maxMaxBufferLength: 30,
			maxBufferSize: 60 * 1000 * 1000,
			backBufferLength: 30,
			startFragPrefetch: true,
			testBandwidth: false,
		});
		detach();
	});
});
