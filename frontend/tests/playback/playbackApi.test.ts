import { AxiosError, AxiosHeaders } from "axios";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import {
	beaconProgress,
	beaconStop,
	createPlaybackSession,
	describePlaybackError,
	getContinueWatching,
	getNextEpisode,
	getSeriesProgress,
	getWatchProgress,
	reportProgress,
	setWatched,
	stopPlaybackSession,
	streamTokenFromUrl,
} from "@/lib/api/playback";
import {
	PROGRESS_INTERVAL_MS,
	startSessionReporting,
} from "@/lib/playback/sessionReporter";
import type { DeviceCapabilities } from "@/lib/playback/capabilities";

vi.mock("@/lib/api", () => {
	const client = {
		get: vi.fn(),
		post: vi.fn(),
		defaults: { baseURL: "/api/v1" },
	};
	return { default: client, api: client };
});

const get = vi.mocked(api.get);
const post = vi.mocked(api.post);

const CAPABILITIES: DeviceCapabilities = {
	videoCodecs: ["h264"],
	audioCodecs: ["aac"],
	containers: ["mp4"],
	nativeHls: false,
	mse: true,
	hdr: { hdr10: false, hlg: false, dolbyVision: false },
	maxHeight: 1080,
	maxAudioChannels: 2,
};

function httpError(status: number, detail?: string) {
	return new AxiosError("failed", "ERR_BAD_REQUEST", undefined, undefined, {
		status,
		statusText: "",
		headers: {},
		config: { headers: new AxiosHeaders() },
		data: detail ? { detail } : {},
	});
}

let sendBeacon: ReturnType<typeof vi.fn>;

beforeEach(() => {
	get.mockReset();
	post.mockReset();
	post.mockResolvedValue({ data: undefined });
	sendBeacon = vi.fn(() => true);
	Object.defineProperty(navigator, "sendBeacon", {
		configurable: true,
		value: sendBeacon,
	});
});

afterEach(() => {
	vi.useRealTimers();
	vi.unstubAllGlobals();
});

describe("playback API wrappers", () => {
	test("creates a session with the request body", async () => {
		post.mockResolvedValueOnce({ data: { playSessionId: "abc" } });
		const session = await createPlaybackSession({
			mediaType: "movie",
			mediaId: 4,
			startPosition: 30,
			maxHeight: 720,
			capabilities: CAPABILITIES,
		});
		expect(session.playSessionId).toBe("abc");
		expect(post).toHaveBeenCalledWith("/playback/sessions", {
			mediaType: "movie",
			mediaId: 4,
			startPosition: 30,
			maxHeight: 720,
			capabilities: CAPABILITIES,
		});
	});

	test("reports progress and stops sessions", async () => {
		await reportProgress("abc", { position: 12, paused: true });
		await stopPlaybackSession("abc", 40);
		expect(post).toHaveBeenNthCalledWith(
			1,
			"/playback/sessions/abc/progress",
			{ position: 12, paused: true },
		);
		expect(post).toHaveBeenNthCalledWith(2, "/playback/sessions/abc/stop", {
			position: 40,
		});
	});

	test("requests progress for several items in one call", async () => {
		get.mockResolvedValueOnce({
			data: {
				"movie:1": {
					position: 10,
					duration: 100,
					watched: false,
					lastWatchedAt: null,
				},
			},
		});
		const progress = await getWatchProgress([
			{ mediaType: "movie", mediaId: 1 },
			{ mediaType: "episode", mediaId: 5 },
		]);
		expect(get).toHaveBeenCalledWith("/playback/progress", {
			params: { items: "movie:1,episode:5" },
		});
		expect(progress["movie:1"].position).toBe(10);
	});

	test("requests a whole series' progress by its id alone", async () => {
		get.mockResolvedValueOnce({
			data: {
				"anime_episode:4": {
					position: 30,
					duration: 1400,
					watched: false,
					lastWatchedAt: null,
				},
			},
		});
		const progress = await getSeriesProgress("anime", 12);
		expect(get).toHaveBeenCalledWith("/playback/progress/series/anime/12");
		expect(progress["anime_episode:4"].position).toBe(30);
	});

	test("skips the request for an empty list", async () => {
		expect(await getWatchProgress([])).toEqual({});
		expect(get).not.toHaveBeenCalled();
	});

	test("marks items watched", async () => {
		await setWatched("episode", 9, true);
		expect(post).toHaveBeenCalledWith("/playback/watched", {
			mediaType: "episode",
			mediaId: 9,
			watched: true,
		});
	});

	test("returns null when there is no next episode", async () => {
		get.mockRejectedValueOnce(httpError(404));
		expect(await getNextEpisode("show", 3)).toBeNull();
		expect(get).toHaveBeenCalledWith("/playback/next/show/3");

		get.mockResolvedValueOnce({
			data: {
				mediaType: "anime_episode",
				mediaId: 8,
				title: "S1E2",
				resumePosition: 0,
			},
		});
		expect((await getNextEpisode("anime", 3))?.mediaId).toBe(8);
	});

	test("loads the continue watching list", async () => {
		get.mockResolvedValueOnce({ data: [] });
		expect(await getContinueWatching()).toEqual([]);
		expect(get).toHaveBeenCalledWith("/playback/continue");
	});

	test("reads the stream token from relative and absolute stream links", () => {
		expect(streamTokenFromUrl("/stream/abc/file?t=tok.sig")).toBe(
			"tok.sig",
		);
		expect(
			streamTokenFromUrl(
				"https://media.example/stream/abc/master.m3u8?t=x",
			),
		).toBe("x");
		expect(streamTokenFromUrl("/stream/abc/file")).toBeNull();
	});

	test("sends progress and stop through a beacon with the stream token", async () => {
		beaconProgress("abc", "tok", { position: 5, paused: false });
		beaconStop("abc", "tok", 6);
		expect(sendBeacon).toHaveBeenCalledTimes(2);
		const [progressUrl, progressBody] = sendBeacon.mock.calls[0];
		expect(progressUrl).toBe(
			"/api/v1/playback/sessions/abc/progress?t=tok",
		);
		expect((progressBody as Blob).type).toBe("text/plain");
		expect(JSON.parse(await (progressBody as Blob).text())).toEqual({
			position: 5,
			paused: false,
		});
		expect(sendBeacon.mock.calls[1][0]).toBe(
			"/api/v1/playback/sessions/abc/stop?t=tok",
		);
	});

	test("falls back to a keepalive fetch when the beacon is refused", () => {
		sendBeacon.mockReturnValue(false);
		const fetchMock = vi.fn(() => Promise.resolve(new Response(null)));
		vi.stubGlobal("fetch", fetchMock);
		beaconStop("abc", "tok", 6);
		expect(fetchMock).toHaveBeenCalledWith(
			"/api/v1/playback/sessions/abc/stop?t=tok",
			expect.objectContaining({ keepalive: true, method: "POST" }),
		);
	});

	test("describes refusals in plain words", () => {
		expect(
			describePlaybackError(httpError(403, "No play permission")),
		).toBe("No play permission");
		expect(describePlaybackError(httpError(403))).toMatch(/permission/);
		expect(describePlaybackError(httpError(409, "busy"))).toMatch(
			/server is busy/,
		);
		expect(describePlaybackError(httpError(404))).toMatch(
			/no playable file/,
		);
		expect(describePlaybackError(new Error("x"))).toBe(
			"Playback could not start.",
		);
	});
});

describe("session progress reporting", () => {
	function fakeMedia() {
		const media = document.createElement("video");
		let paused = false;
		Object.defineProperty(media, "currentTime", {
			configurable: true,
			value: 42,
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

	const SESSION = {
		playSessionId: "s1",
		streamUrl: "/stream/s1/file?t=tok",
	};

	test("reports on an interval and on pause", async () => {
		vi.useFakeTimers();
		const { media, setPaused } = fakeMedia();
		const reporter = startSessionReporting(media, SESSION);

		vi.advanceTimersByTime(PROGRESS_INTERVAL_MS);
		expect(post).toHaveBeenCalledWith("/playback/sessions/s1/progress", {
			position: 42,
			paused: false,
		});

		setPaused(true);
		media.dispatchEvent(new Event("pause"));
		expect(post).toHaveBeenLastCalledWith(
			"/playback/sessions/s1/progress",
			{ position: 42, paused: true },
		);

		reporter.stop();
		await vi.waitFor(() =>
			expect(post).toHaveBeenLastCalledWith(
				"/playback/sessions/s1/stop",
				{
					position: 42,
				},
			),
		);
	});

	test("tells when the last position is saved, after the stop was answered", async () => {
		const { media } = fakeMedia();
		let answerStop: () => void = () => {};
		post.mockImplementation(((url: string) =>
			url.endsWith("/stop")
				? new Promise((resolve) => {
						answerStop = () => resolve({ status: 204, data: "" });
					})
				: Promise.resolve({ status: 204, data: "" })) as never);
		const onSaved = vi.fn();
		const reporter = startSessionReporting(media, SESSION, { onSaved });
		reporter.stop();
		await vi.waitFor(() => expect(post).toHaveBeenCalled());
		expect(onSaved).not.toHaveBeenCalled();
		answerStop();
		await vi.waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1));
	});

	test("a stop waits for the reports on their way, so none reaches an ended session", async () => {
		const answers: Array<() => void> = [];
		post.mockImplementation(
			((url: string) =>
				new Promise((resolve) => {
					if (url.endsWith("/progress"))
						answers.push(() => resolve({ status: 204, data: "" }));
					else resolve({ status: 204, data: "" });
				})) as never,
		);
		const { media } = fakeMedia();
		const reporter = startSessionReporting(media, SESSION);
		// A track that ends reports the end, and the player releases it right after.
		media.dispatchEvent(new Event("ended"));
		reporter.stop();
		media.dispatchEvent(new Event("seeked"));
		await Promise.resolve();
		const urls = () => post.mock.calls.map((call) => call[0]);
		expect(urls()).toEqual(["/playback/sessions/s1/progress"]);
		answers.forEach((answer) => answer());
		await vi.waitFor(() =>
			expect(urls()).toEqual([
				"/playback/sessions/s1/progress",
				"/playback/sessions/s1/stop",
			]),
		);
		// Nothing more is reported for the stopped session.
		reporter.report();
		await Promise.resolve();
		expect(urls()).toHaveLength(2);
	});

	test("a stop that waited sends the position from when it was asked", async () => {
		let answer: () => void = () => {};
		post.mockImplementation(
			((url: string) =>
				new Promise((resolve) => {
					if (url.endsWith("/progress"))
						answer = () => resolve({ status: 204, data: "" });
					else resolve({ status: 204, data: "" });
				})) as never,
		);
		const { media } = fakeMedia();
		const reporter = startSessionReporting(media, SESSION);
		reporter.report();
		reporter.stop();
		media.currentTime = 99;
		answer();
		await vi.waitFor(() =>
			expect(post).toHaveBeenLastCalledWith(
				"/playback/sessions/s1/stop",
				{
					position: 42,
				},
			),
		);
	});

	test("reports the end of the item", () => {
		const { media } = fakeMedia();
		const reporter = startSessionReporting(media, SESSION);
		media.dispatchEvent(new Event("ended"));
		expect(post).toHaveBeenLastCalledWith(
			"/playback/sessions/s1/progress",
			{ position: 42, paused: true, ended: true },
		);
		reporter.stop();
	});

	test("ends the session with a beacon when the page closes", () => {
		const { media } = fakeMedia();
		const reporter = startSessionReporting(media, SESSION);
		window.dispatchEvent(new Event("pagehide"));
		expect(sendBeacon).toHaveBeenCalledWith(
			"/api/v1/playback/sessions/s1/stop?t=tok",
			expect.any(Blob),
		);
		// The session already ended, so leaving the component sends nothing more.
		post.mockClear();
		reporter.stop();
		expect(post).not.toHaveBeenCalled();
	});
});
