import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import ActivityPage from "@/app/activity/page";
import { startSessionReporting } from "@/lib/playback/sessionReporter";
import { notifySessionStopped } from "@/lib/playback/stopNotices";
import type { RealtimeMessage } from "@/lib/realtime";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => {
	const client = {
		get: vi.fn(),
		post: vi.fn(),
		put: vi.fn(),
		delete: vi.fn(),
		defaults: { baseURL: "/api/v1" },
	};
	return { default: client, api: client };
});
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock("next/image", () => ({
	default: ({ src, alt }: { src: string; alt: string }) => (
		// eslint-disable-next-line @next/next/no-img-element -- A plain image stands in for next/image in tests.
		<img src={src} alt={alt} />
	),
}));
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({ hasPermission: () => true }),
}));
vi.mock("@/components/toast/ToastProvider", () => ({
	useToast: () => ({ success: vi.fn(), error: vi.fn() }),
}));

const handlers = new Set<(message: RealtimeMessage) => void>();
vi.mock("@/contexts/RealtimeContext", () => ({
	useRealtime: () => ({
		subscribe: (handler: (message: RealtimeMessage) => void) => {
			handlers.add(handler);
			return () => handlers.delete(handler);
		},
	}),
}));

const get = vi.mocked(api.get);
const post = vi.mocked(api.post);

const SESSION = {
	playSessionId: "play-1",
	user: { id: 2, username: "Mia-Viewer" },
	profile: { id: 3, name: "Kids-Profile" },
	device: {
		name: "Windows computer",
		browser: "Chrome",
		os: "Windows",
		kind: "browser",
		address: "203.0.113.9",
	},
	remote: true,
	media: {
		mediaType: "movie",
		mediaId: 7,
		title: "Sample-Movie",
		posterUrl: "https://image.tmdb.org/t/p/w500/poster.jpg",
		backdropUrl: "https://image.tmdb.org/t/p/w1280/backdrop.jpg",
	},
	method: "transcode",
	streamType: "hls",
	reasons: ["The browser can't decode HEVC video."],
	video: {
		source: {
			codec: "hevc",
			width: 3840,
			height: 2160,
			hdrType: "HDR10",
			fps: 24,
		},
		action: "convert",
		codec: "h264",
		height: 1080,
		bitrate: 8_000_000,
		toneMap: true,
		burnSubtitle: false,
	},
	audio: {
		source: {
			codec: "truehd",
			channels: 8,
			language: "eng",
			bitRate: null,
		},
		action: "convert",
		codec: "aac",
		channels: 2,
		bitrate: 192_000,
	},
	rung: { height: 1080, bitrate: 8_000_000 },
	duration: 7200,
	position: 600,
	paused: true,
	positionAt: 1000,
	startedAt: "2026-12-01T10:00:00+00:00",
	live: null,
};

const ACTIVITY = {
	sessions: [SESSION],
	host: {
		sampledAt: null,
		load: null,
		encoderSlots: { used: 1, limit: 8, gpu: "nvidia" },
		conversions: { active: 1, running: null, limit: 4, automatic: true },
		cache: null,
	},
	loadHistory: [
		{
			at: 900,
			cpu: 20,
			memory: 40,
			gpu: 10,
			encoder: 5,
			decoder: 1,
			networkBytesPerSecond: 500_000,
			conversions: 1,
		},
	],
	watchedSeconds: 30,
	now: 1000,
};

const LIVE = {
	at: 2000,
	loadPoint: {
		at: 2000,
		cpu: 40,
		memory: 50,
		gpu: 55,
		encoder: 33,
		decoder: 11,
		networkBytesPerSecond: 1_000_000,
		conversions: 1,
	},
	host: {
		cpu: { percent: 40, perCore: [30, 50], cores: 2 },
		memory: { totalBytes: 1024 ** 3, usedBytes: 512 * 1024 ** 2 },
		gpus: [
			{
				index: 0,
				name: "Test-GPU-Name",
				utilization: 55,
				encoderUtilization: 33,
				decoderUtilization: 11,
				memoryUsedBytes: 1024 ** 3,
				memoryTotalBytes: 2 * 1024 ** 3,
			},
		],
	},
	encoderSlots: { used: 1, limit: 8, gpu: "nvidia" },
	runningConversions: 1,
	cache: { usedBytes: 1024 ** 2, maxBytes: 1024 ** 3 },
	sessions: {
		"play-1": {
			bytesSent: 1000,
			bytesPerSecond: 1_000_000,
			encoder: "gpu",
			hardware: "nvidia",
			rendition: "abc",
			sharedWith: 2,
			ffmpeg: "converting",
			ffmpegRuns: 1,
			segment: 3,
			segmentStart: 6,
			lastRequestSecondsAgo: 0.5,
		},
	},
};

function emit(message: RealtimeMessage) {
	act(() => {
		handlers.forEach((handler) => handler(message));
	});
}

const HISTORY_ENTRY = {
	id: 1,
	playSessionId: "play-1",
	userId: 2,
	username: "History-Viewer",
	profileName: null,
	deviceName: "Mac",
	remote: false,
	mediaType: "movie",
	mediaId: 7,
	title: "History-Movie",
	subtitle: null,
	method: "direct",
	streamType: "file",
	details: { reasons: [] },
	duration: 600,
	startPosition: 0,
	lastPosition: 300,
	startedAt: "2026-12-01T10:00:00+00:00",
	endedAt: "2026-12-01T10:05:00+00:00",
	watchedSeconds: 300,
	endReason: "admin",
	stoppedBy: 1,
	stopMessage: "Maintenance-Message",
};

const COMPLETED_DOWNLOAD = {
	id: 5,
	media_id: 7,
	media_type: "movie",
	item_url: "/movies/7",
	torrent_hash: "c".repeat(40),
	torrent_title: "Completed-Release",
	indexer: "Test-Indexer",
	quality: "1080p",
	size: 1024 ** 3,
	status: "completed",
	progress: 1,
	download_client: "qbittorrent",
	started_at: "2026-11-30T08:00:00+00:00",
	completed_at: "2026-11-30T09:00:00+00:00",
	error_message: null,
};

const POOL = {
	relayOnline: true,
	linkPort: 9000,
	server: {},
	workers: [
		{ id: 1, name: "Worker-A", online: true },
		{ id: 2, name: "Worker-B", online: false },
	],
};

// Answers every request the Activity page makes.
function answerPage(activity: unknown = ACTIVITY) {
	get.mockImplementation(async (url: string) => {
		if (url === "/playback/activity") return { data: activity };
		if (url === "/playback/history")
			return { data: { total: 1, items: [HISTORY_ENTRY] } };
		if (url === "/compute-pool") return { data: POOL };
		if (url === "/history/") return { data: [COMPLETED_DOWNLOAD] };
		if (url === "/history/statuses")
			return {
				data: {
					active: ["downloading"],
					completed: ["completed"],
					failed: ["failed"],
				},
			};
		if (url === "/mesh/holds") return { data: { holds: [] } };
		if (url === "/downloads/stats")
			return {
				data: {
					configured: true,
					counts: { downloading: 3, seeding: 4 },
					download_speed: 2048,
					upload_speed: 1024,
				},
			};
		if (url === "/downloads/torrents")
			return { data: { configured: true, torrents: [] } };
		throw new Error(`unexpected ${url}`);
	});
}

beforeEach(() => {
	get.mockReset();
	post.mockReset();
	handlers.clear();
});

describe("Activity page now playing", () => {
	test("lists the session as a card and takes live figures from the socket", async () => {
		answerPage();
		renderWithClient(<ActivityPage />);

		expect(await screen.findByText("Sample-Movie")).toBeTruthy();
		expect(screen.getByText(/Mia-Viewer, Kids-Profile/)).toBeTruthy();
		expect(screen.getByText("Remote")).toBeTruthy();
		expect(screen.getByText("Conversion")).toBeTruthy();
		expect(screen.getByText("HEVC 3840x2160 HDR10")).toBeTruthy();
		expect(
			screen.getByText("H.264 1080p 8.0 Mbps tone mapped to SDR"),
		).toBeTruthy();
		expect(screen.getByText("TrueHD 8 ch eng")).toBeTruthy();
		expect(screen.getByText("AAC 2 ch 192 kbps")).toBeTruthy();
		expect(screen.getByText(/10:00 of 2:00:00, paused/)).toBeTruthy();
		expect(screen.getByText(/Waiting for the first reading/)).toBeTruthy();
		expect(
			screen.getByText("The browser can't decode HEVC video."),
		).toBeTruthy();
		expect(get).toHaveBeenCalledWith("/playback/activity");

		emit({ type: "playback_activity_stats", stats: LIVE });
		expect(await screen.findByText("Test-GPU-Name")).toBeTruthy();
		// Bandwidth on the session card, and network out on the Server load chart card.
		expect(screen.getAllByText("8.0 Mbps")).toHaveLength(2);
		expect(screen.getByText(/shared by 2 viewers/)).toBeTruthy();
		expect(screen.getByText(/GPU, converting/)).toBeTruthy();
	});

	test("the summary strip shows people, conversions, pool and downloads, and the load panel the host figures", async () => {
		answerPage();
		renderWithClient(<ActivityPage />);
		await screen.findByText("Sample-Movie");
		emit({ type: "playback_activity_stats", stats: LIVE });

		expect(await screen.findByText("Watching now")).toBeTruthy();
		expect(screen.getByText("1 session, 1 remote")).toBeTruthy();
		expect(screen.getByText("1 of 4")).toBeTruthy();
		expect(screen.getByText("GPU 1, CPU 0")).toBeTruthy();
		// The GPU card's encoder and decoder meters, and the host and GPU memory meters.
		expect(screen.getByText("33%")).toBeTruthy();
		expect(screen.getByText("11%")).toBeTruthy();
		expect(screen.getByText("512 MB of 1 GB")).toBeTruthy();
		expect(screen.getByText("1 GB of 2 GB")).toBeTruthy();
		expect(await screen.findByText("Pool workers online")).toBeTruthy();
		expect(screen.getByText("1 of 2")).toBeTruthy();
		expect(screen.getByText("Relay online")).toBeTruthy();
		expect(await screen.findByText("4 seeding")).toBeTruthy();
		expect(
			screen.getByText("Downloading").closest("a")?.getAttribute("href"),
		).toBe("/downloads");
	});

	test("a change message reads the list again", async () => {
		answerPage();
		renderWithClient(<ActivityPage />);
		await screen.findByText("Sample-Movie");
		const calls = get.mock.calls.filter(
			([url]) => url === "/playback/activity",
		).length;
		emit({ type: "playback_activity_changed" });
		await waitFor(() =>
			expect(
				get.mock.calls.filter(([url]) => url === "/playback/activity")
					.length,
			).toBeGreaterThan(calls),
		);
	});

	test("stop sends the message to the server", async () => {
		answerPage();
		post.mockResolvedValue({ data: "" });
		renderWithClient(<ActivityPage />);
		await screen.findByText("Sample-Movie");

		fireEvent.click(screen.getByRole("button", { name: "Stop" }));
		fireEvent.change(screen.getByRole("textbox"), {
			target: { value: "Restarting the server" },
		});
		const buttons = screen.getAllByRole("button", { name: "Stop" });
		fireEvent.click(buttons[buttons.length - 1]);
		await waitFor(() =>
			expect(post).toHaveBeenCalledWith(
				"/playback/activity/play-1/stop",
				{ message: "Restarting the server" },
			),
		);
		await waitFor(() => expect(screen.queryByRole("textbox")).toBeNull());
	});

	test("the stop dialog closes on Escape", async () => {
		answerPage();
		renderWithClient(<ActivityPage />);
		await screen.findByText("Sample-Movie");
		fireEvent.click(screen.getByRole("button", { name: "Stop" }));
		expect(screen.getByRole("textbox")).toBeTruthy();
		fireEvent.keyDown(document, { key: "Escape" });
		await waitFor(() => expect(screen.queryByRole("textbox")).toBeNull());
		expect(post).not.toHaveBeenCalled();
	});

	test("an empty list is told once, by the Watching now tile", async () => {
		answerPage({ ...ACTIVITY, sessions: [] });
		renderWithClient(<ActivityPage />);
		expect(await screen.findByText("Nothing is playing")).toBeTruthy();
		expect(screen.queryByText("Playing now")).toBeNull();
		expect(screen.queryByText("Nothing is playing right now.")).toBeNull();
	});
});

describe("stop from the dashboard in the player", () => {
	function playingMedia() {
		const media = document.createElement("video");
		let paused = false;
		Object.defineProperty(media, "paused", {
			configurable: true,
			get: () => paused,
		});
		const pause = vi.fn(() => {
			paused = true;
		});
		Object.defineProperty(media, "pause", {
			configurable: true,
			value: pause,
		});
		return { media, pause };
	}

	test("the reporter pauses and shows the administrator's message", () => {
		const { media, pause } = playingMedia();
		const onLimitReached = vi.fn();
		const reporter = startSessionReporting(
			media,
			{ playSessionId: "play-9", streamUrl: "/stream/play-9/file?t=tok" },
			{ onLimitReached },
		);
		expect(notifySessionStopped("other", "Not this one")).toBe(0);
		expect(notifySessionStopped("play-9", "Server maintenance")).toBe(1);
		expect(pause).toHaveBeenCalled();
		expect(onLimitReached).toHaveBeenCalledWith("Server maintenance");
		reporter.stop();
		// The server already ended the session, so no stop call follows.
		expect(post).not.toHaveBeenCalledWith(
			"/playback/sessions/play-9/stop",
			expect.anything(),
		);
		expect(notifySessionStopped("play-9", "Again")).toBe(0);
	});
});

describe("Activity page history", () => {
	test("lists finished playback and completed downloads grouped by day", async () => {
		answerPage();
		renderWithClient(<ActivityPage />);

		expect(await screen.findByText("History-Movie")).toBeTruthy();
		expect(screen.getByText(/History-Viewer/)).toBeTruthy();
		expect(screen.getByText("Stopped by an administrator")).toBeTruthy();
		expect(screen.getByText(/Maintenance-Message/)).toBeTruthy();
		expect(screen.getByText(/Reached 5:00 of 10:00/)).toBeTruthy();
		expect(screen.getByText("Finished Playback (1)")).toBeTruthy();
		expect(await screen.findByText("Completed-Release")).toBeTruthy();
		expect(get).toHaveBeenCalledWith("/playback/history", {
			params: { limit: 50, offset: 0 },
		});
		expect(get).toHaveBeenCalledWith("/history/", {
			params: { limit: 50, skip: 0 },
		});
	});

	test("the type filter shows only playback", async () => {
		answerPage();
		renderWithClient(<ActivityPage />);
		await screen.findByText("Completed-Release");
		fireEvent.click(screen.getByRole("button", { name: "Activity shown" }));
		fireEvent.click(
			await screen.findByRole("option", { name: "Playback" }),
		);
		await waitFor(() =>
			expect(screen.queryByText("Completed-Release")).toBeNull(),
		);
		expect(screen.getByText("History-Movie")).toBeTruthy();
	});

	test("the person filter leaves out downloads", async () => {
		answerPage();
		renderWithClient(<ActivityPage />);
		await screen.findByText("Completed-Release");
		fireEvent.click(screen.getByRole("button", { name: "Person" }));
		fireEvent.click(
			await screen.findByRole("option", { name: "History-Viewer" }),
		);
		await waitFor(() =>
			expect(screen.queryByText("Completed-Release")).toBeNull(),
		);
		expect(screen.getByText("History-Movie")).toBeTruthy();
	});
});
