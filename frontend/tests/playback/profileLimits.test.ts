import { AxiosError, AxiosHeaders } from "axios";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import { reportProgress } from "@/lib/api/playback";
import {
	createProfile,
	describeProfileError,
	isValidPin,
	listProfiles,
	selectProfile,
	updateProfile,
} from "@/lib/api/profiles";
import {
	PROGRESS_INTERVAL_MS,
	startSessionReporting,
} from "@/lib/playback/sessionReporter";

vi.mock("@/lib/api", () => {
	const client = {
		get: vi.fn(),
		post: vi.fn(),
		patch: vi.fn(),
		delete: vi.fn(),
		defaults: { baseURL: "/api/v1" },
	};
	return { default: client, api: client };
});

const get = vi.mocked(api.get);
const post = vi.mocked(api.post);
const patch = vi.mocked(api.patch);

const SESSION = { playSessionId: "s1", streamUrl: "/stream/s1/file?t=tok" };
const REASON = "Mia has used up today's watch time. It resets at midnight.";

function playingMedia() {
	const media = document.createElement("video");
	let paused = false;
	Object.defineProperty(media, "currentTime", {
		configurable: true,
		value: 30,
		writable: true,
	});
	Object.defineProperty(media, "paused", {
		configurable: true,
		get: () => paused,
	});
	const pause = vi.fn(() => {
		paused = true;
	});
	Object.defineProperty(media, "pause", { configurable: true, value: pause });
	return { media, pause };
}

beforeEach(() => {
	get.mockReset();
	post.mockReset();
	patch.mockReset();
});

afterEach(() => {
	vi.useRealTimers();
});

describe("progress answers", () => {
	test("a 204 answer keeps playing", async () => {
		post.mockResolvedValueOnce({ data: "" });
		expect(await reportProgress("s1", { position: 1, paused: false })).toBe(
			null,
		);
	});

	test("a stop answer carries the reason", async () => {
		post.mockResolvedValueOnce({ data: { stop: true, reason: REASON } });
		expect(
			await reportProgress("s1", { position: 1, paused: false }),
		).toEqual({ stop: true, reason: REASON });
	});

	test("the reporter pauses, stops reporting and passes the reason on", async () => {
		vi.useFakeTimers();
		post.mockResolvedValue({ data: { stop: true, reason: REASON } });
		const { media, pause } = playingMedia();
		const onLimitReached = vi.fn();
		const reporter = startSessionReporting(media, SESSION, {
			onLimitReached,
		});

		vi.advanceTimersByTime(PROGRESS_INTERVAL_MS);
		await vi.waitFor(() =>
			expect(onLimitReached).toHaveBeenCalledWith(REASON),
		);
		expect(pause).toHaveBeenCalled();

		post.mockClear();
		vi.advanceTimersByTime(PROGRESS_INTERVAL_MS * 2);
		reporter.stop();
		// The server already ended the session, so nothing more is sent.
		expect(post).not.toHaveBeenCalled();
	});

	test("without a callback the reason is shown in an alert", async () => {
		vi.useFakeTimers();
		post.mockResolvedValue({ data: { stop: true, reason: REASON } });
		const alert = vi.spyOn(window, "alert").mockImplementation(() => {});
		const { media } = playingMedia();
		const reporter = startSessionReporting(media, SESSION);
		reporter.report();
		await vi.waitFor(() => expect(alert).toHaveBeenCalledWith(REASON));
		reporter.stop();
		alert.mockRestore();
	});
});

describe("profiles api", () => {
	test("lists, creates, changes and selects profiles", async () => {
		get.mockResolvedValueOnce({ data: [{ id: 1, name: "Sam" }] });
		expect(await listProfiles()).toEqual([{ id: 1, name: "Sam" }]);
		expect(get).toHaveBeenCalledWith("/profiles");

		post.mockResolvedValueOnce({ data: { id: 2, name: "Kid" } });
		await createProfile({ name: "Kid", isKids: true });
		expect(post).toHaveBeenLastCalledWith("/profiles", {
			name: "Kid",
			isKids: true,
		});

		patch.mockResolvedValueOnce({ data: { id: 2 } });
		await updateProfile(2, { pin: null, currentPin: "1234" });
		expect(patch).toHaveBeenLastCalledWith("/profiles/2", {
			pin: null,
			currentPin: "1234",
		});

		post.mockResolvedValueOnce({ data: { id: 2 } });
		await selectProfile(2, "1234");
		expect(post).toHaveBeenLastCalledWith("/profiles/2/select", {
			pin: "1234",
		});
		post.mockResolvedValueOnce({ data: { id: 1 } });
		await selectProfile(1);
		expect(post).toHaveBeenLastCalledWith("/profiles/1/select", {});
	});

	test("checks PINs and describes errors", () => {
		expect(isValidPin("1234")).toBe(true);
		expect(isValidPin("12345678")).toBe(true);
		expect(isValidPin("123")).toBe(false);
		expect(isValidPin("12a4")).toBe(false);

		const limited = new AxiosError(
			"failed",
			"ERR_BAD_REQUEST",
			undefined,
			undefined,
			{
				status: 429,
				statusText: "",
				headers: { "retry-after": "600" },
				config: { headers: new AxiosHeaders() },
				data: {},
			},
		);
		expect(describeProfileError(limited)).toBe(
			"Too many wrong PINs. Try again in 10 minutes.",
		);
	});
});
