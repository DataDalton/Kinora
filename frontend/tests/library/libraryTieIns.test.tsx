import {
	act,
	fireEvent,
	renderHook,
	screen,
	waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import {
	aboutTime,
	arrivingLabel,
	arrivingStatus,
	arrivingText,
	type ArrivingEntry,
	type FlaggedFile,
} from "@/lib/api/libraryTieIns";
import {
	dispatchStreamProblem,
	streamProblemOf,
} from "@/lib/playback/streamProblems";
import {
	STALL_REPORT_MS,
	useFileHealthReports,
} from "@/components/player/useFileHealthReports";
import {
	ArrivingBanner,
	ArrivingSoonRow,
} from "@/components/watch/ArrivingSoon";
import FileHealthCard, {
	reportSummary,
} from "@/components/settings/FileHealthCard";
import MeshOffsetHint from "@/components/player/MeshOffsetHint";
import type {
	PlaybackSession,
	PlaybackSubtitleTrack,
} from "@/lib/api/playback";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => {
	const client = {
		get: vi.fn(),
		post: vi.fn(),
		patch: vi.fn(),
		delete: vi.fn(),
	};
	return { default: client, api: client };
});

const push = vi.fn();
vi.mock("next/navigation", () => ({
	useRouter: () => ({ push, replace: vi.fn(), back: vi.fn() }),
	usePathname: () => "/watch",
}));

let canManageDownloads = true;
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({
		hasPermission: (permission: string) =>
			permission === "system.downloads" && canManageDownloads,
	}),
}));

const toastSuccess = vi.fn();
const toastError = vi.fn();
vi.mock("@/components/toast/ToastProvider", () => ({
	useToast: () => ({ success: toastSuccess, error: toastError }),
}));

const get = vi.mocked(api.get);
const post = vi.mocked(api.post);

function entry(overrides: Partial<ArrivingEntry> = {}): ArrivingEntry {
	return {
		hash: "a".repeat(40),
		mediaType: "show",
		mediaId: 9,
		title: "Harbor Lights",
		posterPath: "/poster.jpg",
		backdropPath: null,
		episodes: [
			{
				mediaType: "episode",
				id: 55,
				season: 1,
				episode: 6,
				title: "Six",
				stillPath: null,
				hasFile: false,
			},
		],
		progress: 0.4,
		state: "downloading",
		secondsLeft: 1200,
		speed: 500_000,
		...overrides,
	};
}

beforeEach(() => {
	get.mockReset();
	post.mockReset();
	push.mockReset();
	toastSuccess.mockReset();
	toastError.mockReset();
	canManageDownloads = true;
});

afterEach(() => {
	vi.useRealTimers();
});

describe("arriving text", () => {
	test("says what arrives and when", () => {
		expect(arrivingText(entry())).toBe(
			"Episode 6 arriving in about 20 minutes",
		);
		expect(aboutTime(30)).toBe("a minute or less");
		expect(aboutTime(3 * 3600)).toBe("about 3 hours");
		expect(aboutTime(5400)).toBe("about 1.5 hours");
		expect(aboutTime(3 * 86400)).toBe("about 3 days");
		const movie = entry({
			mediaType: "movie",
			title: "Night Train",
			episodes: [],
		});
		expect(arrivingText(movie)).toBe(
			"Night Train arriving in about 20 minutes",
		);
		expect(arrivingStatus(entry({ state: "importing" }))).toBe(
			"Being added to the library",
		);
		expect(
			arrivingStatus(entry({ state: "stalled", secondsLeft: null })),
		).toBe("Downloading slowly, 40% so far");
		const season = entry({
			episodes: [1, 2, 3].map((episode) => ({
				mediaType: "episode" as const,
				id: episode,
				season: 2,
				episode,
				title: null,
				stillPath: null,
				hasFile: false,
			})),
		});
		expect(arrivingLabel(season)).toBe("Season 2, episodes 1 to 3");
	});

	test("the home row lists arriving items and stays away when nothing arrives", async () => {
		get.mockResolvedValueOnce({
			data: { entries: [entry()], playWhileDownloading: false },
		});
		renderWithClient(<ArrivingSoonRow />);
		expect(
			await screen.findByRole("heading", { name: "Arriving soon" }),
		).toBeTruthy();
		const link = screen.getByRole("link", { name: /Harbor Lights/ });
		expect(link.getAttribute("href")).toBe("/watch/show/9");
		expect(screen.getByText("Episode 6, in about 20 minutes")).toBeTruthy();
		expect(get).toHaveBeenCalledWith("/library-tie-ins/arriving", {
			params: undefined,
		});

		get.mockResolvedValueOnce({
			data: { entries: [], playWhileDownloading: false },
		});
		const { container } = renderWithClient(<ArrivingSoonRow />);
		await waitFor(() => expect(get).toHaveBeenCalledTimes(2));
		expect(container.textContent).toBe("");
	});
});

describe("play while downloading", () => {
	test("is offered only when the user turned it on", async () => {
		get.mockResolvedValue({
			data: { entries: [entry()], playWhileDownloading: false },
		});
		renderWithClient(<ArrivingBanner mediaType="show" mediaId={9} />);
		expect(
			await screen.findByText("Episode 6 arriving in about 20 minutes"),
		).toBeTruthy();
		expect(
			screen.queryByRole("button", { name: /Play while downloading/ }),
		).toBeNull();
		expect(get).toHaveBeenCalledWith("/library-tie-ins/arriving", {
			params: { mediaType: "show", mediaId: 9 },
		});
	});

	test("waits for enough of the file, then opens the player on it", async () => {
		get.mockResolvedValue({
			data: { entries: [entry()], playWhileDownloading: true },
		});
		post.mockResolvedValueOnce({
			data: { ready: false, secondsUntilReady: 90, hash: "a".repeat(40) },
		});
		post.mockResolvedValueOnce({
			data: { ready: true, secondsUntilReady: 0 },
		});
		renderWithClient(<ArrivingBanner mediaType="show" mediaId={9} />);
		const button = await screen.findByRole("button", {
			name: "Play while downloading",
		});
		vi.useFakeTimers({ shouldAdvanceTime: true });
		fireEvent.click(button);
		expect(
			await screen.findByText(
				/Starts once enough has arrived, in about 2 minutes/,
			),
		).toBeTruthy();
		expect(post).toHaveBeenCalledWith("/library-tie-ins/partial/prepare", {
			mediaType: "episode",
			mediaId: 55,
		});
		await act(async () => {
			await vi.advanceTimersByTimeAsync(5_000);
		});
		await waitFor(() =>
			expect(push).toHaveBeenCalledWith("/play/episode/55?downloading=1"),
		);
	});

	test("shows why it could not start", async () => {
		get.mockResolvedValue({
			data: { entries: [entry()], playWhileDownloading: true },
		});
		post.mockRejectedValueOnce({
			isAxiosError: true,
			response: {
				status: 404,
				data: { detail: "This item is not downloading right now." },
			},
		});
		renderWithClient(<ArrivingBanner mediaType="show" mediaId={9} />);
		fireEvent.click(
			await screen.findByRole("button", {
				name: "Play while downloading",
			}),
		);
		expect(await screen.findByRole("alert")).toBeTruthy();
		expect(push).not.toHaveBeenCalled();
	});
});

describe("file health reports", () => {
	test("classifies hls.js errors the file may cause", () => {
		expect(
			streamProblemOf({
				fatal: false,
				type: "mediaError",
				details: "bufferAppendError",
			}),
		).toEqual({
			kind: "segment",
			detail: "bufferAppendError",
		});
		expect(
			streamProblemOf({
				fatal: false,
				type: "networkError",
				details: "fragLoadError",
				response: { code: 500 },
			}),
		)?.toEqual({ kind: "segment", detail: "fragLoadError 500" });
		expect(
			streamProblemOf({
				fatal: true,
				type: "networkError",
				details: "fragLoadError",
				response: { code: 410 },
			}),
		).toBeNull();
		expect(
			streamProblemOf({
				fatal: true,
				type: "mediaError",
				details: "bufferStalledError",
			}),
		).toBeNull();
		expect(
			streamProblemOf({
				fatal: true,
				type: "mediaError",
				details: "fragDecryptError",
			})?.kind,
		).toBe("decode");
		expect(
			streamProblemOf({
				fatal: true,
				type: "networkError",
				details: "manifestLoadError",
			}),
		).toBeNull();
	});

	test("reports each kind once per session and long stalls only", async () => {
		vi.useFakeTimers();
		post.mockResolvedValue({ data: { counted: true, flagged: false } });
		const video = document.createElement("video");
		Object.defineProperty(video, "paused", {
			value: false,
			configurable: true,
		});
		const session = { playSessionId: "s".repeat(36) } as PlaybackSession;
		renderHook(() => useFileHealthReports({ current: video }, session));

		dispatchStreamProblem(video, {
			kind: "segment",
			detail: "bufferAppendError",
		});
		dispatchStreamProblem(video, {
			kind: "segment",
			detail: "fragParsingError",
		});
		expect(post).toHaveBeenCalledTimes(1);
		expect(post.mock.calls[0][0]).toBe("/library-tie-ins/health/reports");
		expect(post.mock.calls[0][1]).toMatchObject({
			playSessionId: "s".repeat(36),
			kind: "segment",
			client: "web",
		});

		video.dispatchEvent(new Event("waiting"));
		vi.advanceTimersByTime(STALL_REPORT_MS - 1000);
		video.dispatchEvent(new Event("playing"));
		vi.advanceTimersByTime(5000);
		expect(post).toHaveBeenCalledTimes(1);

		video.dispatchEvent(new Event("seeking"));
		video.dispatchEvent(new Event("waiting"));
		vi.advanceTimersByTime(STALL_REPORT_MS + 1000);
		expect(post).toHaveBeenCalledTimes(1);

		video.dispatchEvent(new Event("seeked"));
		video.dispatchEvent(new Event("waiting"));
		vi.advanceTimersByTime(STALL_REPORT_MS + 1000);
		expect(post).toHaveBeenCalledTimes(2);
		expect(post.mock.calls[1][1]).toMatchObject({ kind: "stall" });
	});
});

describe("flagged files", () => {
	const flagged: FlaggedFile = {
		fileId: 4,
		title: "Night Train",
		mediaType: "movie",
		mediaId: 7,
		filePath: "/kinora/media/Night Train.mkv",
		flaggedAt: "2026-12-01T10:00:00Z",
		replacementRequestedAt: null,
		replacementDownloading: false,
		sessions: 3,
		countedSessions: 3,
		reports: { decode: 2, segment: 1, stall: 0 },
		lastReportAt: "2026-12-01T10:00:00Z",
		release: {
			infoHash: "b".repeat(40),
			title: "Night.Train.2021.1080p-GRP",
		},
	};

	test("summarizes reports", () => {
		expect(reportSummary(flagged)).toBe(
			"3 sessions with problems, 2 with decode errors and 1 with broken segments",
		);
	});

	test("downloads a replacement only after the admin confirms", async () => {
		get.mockResolvedValue({ data: { files: [flagged], flagSessions: 3 } });
		post.mockResolvedValue({
			data: { byHash: true, byTitle: true, searching: true },
		});
		renderWithClient(<FileHealthCard />);
		expect(
			await screen.findByText("Night.Train.2021.1080p-GRP"),
		).toBeTruthy();
		fireEvent.click(
			screen.getByRole("button", { name: "Download a replacement" }),
		);
		expect(post).not.toHaveBeenCalled();
		const buttons = await screen.findAllByRole("button", {
			name: "Download a replacement",
		});
		fireEvent.click(buttons[buttons.length - 1]);
		await waitFor(() =>
			expect(post).toHaveBeenCalledWith(
				"/library-tie-ins/health/4/replace",
			),
		);
		await waitFor(() => expect(toastSuccess).toHaveBeenCalled());

		fireEvent.click(screen.getByRole("button", { name: "Dismiss" }));
		await waitFor(() =>
			expect(post).toHaveBeenCalledWith(
				"/library-tie-ins/health/4/dismiss",
			),
		);
	});

	test("stays hidden from users who do not manage downloads", () => {
		canManageDownloads = false;
		const { container } = renderWithClient(<FileHealthCard />);
		expect(container.textContent).toBe("");
		expect(get).not.toHaveBeenCalled();
	});
});

describe("mesh subtitle delays", () => {
	const track = { index: 3, trackKey: "s:3" } as PlaybackSubtitleTrack;

	test("suggests the delay members use and applies it on request", async () => {
		get.mockResolvedValue({
			data: { tracks: { "s:3": { offsetMs: 1250, members: 2 } } },
		});
		const apply = vi.fn();
		renderWithClient(
			<MeshOffsetHint
				playSessionId="p"
				track={track}
				offsetMs={0}
				onApply={apply}
			/>,
		);
		expect(
			await screen.findByText(
				"2 mesh members use +1.25 s for this release",
			),
		).toBeTruthy();
		fireEvent.click(screen.getByRole("button", { name: "Use it" }));
		expect(apply).toHaveBeenCalledWith(1250);
	});

	test("says nothing when the delay is already in use", async () => {
		get.mockResolvedValue({
			data: { tracks: { "s:3": { offsetMs: 1250, members: 2 } } },
		});
		const { container } = renderWithClient(
			<MeshOffsetHint
				playSessionId="p"
				track={track}
				offsetMs={1250}
				onApply={vi.fn()}
			/>,
		);
		await waitFor(() => expect(get).toHaveBeenCalled());
		expect(container.textContent).toBe("");
	});
});
