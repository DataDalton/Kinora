import {
	act,
	fireEvent,
	render,
	screen,
	waitFor,
	within,
} from "@testing-library/react";
import { AxiosError, AxiosHeaders } from "axios";
import { beforeAll, beforeEach, describe, expect, test, vi } from "vitest";
import { useState } from "react";
import {
	MusicPlayerProvider,
	useMusicPlayer,
} from "@/components/player/MusicPlayerContext";
import VideoPlayer from "@/components/player/VideoPlayer";
import {
	checkPlaybackSession,
	createPlaybackSession,
	stopPlaybackSession,
	type PlaybackSession,
} from "@/lib/api/playback";
import { attachStream } from "@/lib/playback/attachStream";
import { volumeStore } from "@/lib/playback/volumeStore";
import { stubMediaElements } from "./mediaElementStub";

vi.mock("@/lib/api/playback", async (importOriginal) => {
	const actual = await importOriginal<typeof import("@/lib/api/playback")>();
	return {
		...actual,
		createPlaybackSession: vi.fn(),
		stopPlaybackSession: vi.fn(() => Promise.resolve()),
		reportProgress: vi.fn(() => Promise.resolve()),
		checkPlaybackSession: vi.fn(),
		getPlaybackSessionStats: vi.fn(async () => ({
			playSessionId: "first",
			method: "transcode",
			streamType: "hls",
			container: "matroska,webm",
			sourceBitrate: 24_000_000,
			video: {
				codec: "hevc",
				profile: "Main 10",
				width: 3840,
				height: 2160,
				fps: 23.976,
				pixFmt: "yuv420p10le",
				hdrType: "HDR10",
			},
			output: {
				videoAction: "convert",
				videoCodec: "h264",
				height: 1080,
				bitrate: 8_000_000,
				toneMap: true,
				burnSubtitle: false,
				audioAction: "copy",
				audioCodec: null,
				audioChannels: null,
				audioBitrate: null,
			},
			encoder: {
				location: "gpu",
				hardware: "nvidia",
				worker: null,
				label: "NVIDIA NVENC",
			},
		})),
	};
});
vi.mock("@/lib/playback/capabilities", () => ({
	detectCapabilities: vi.fn(async () => ({
		videoCodecs: ["h264"],
		audioCodecs: ["aac"],
		containers: ["mp4"],
		nativeHls: false,
		mse: true,
		hdr: { hdr10: false, hlg: false, dolbyVision: false },
		maxHeight: 1080,
		maxAudioChannels: 2,
	})),
}));
vi.mock("@/lib/playback/attachStream", () => ({
	attachStream: vi.fn(async () => () => {}),
	preloadHls: vi.fn(),
}));

const createSession = vi.mocked(createPlaybackSession);
const stopSession = vi.mocked(stopPlaybackSession);
const checkSession = vi.mocked(checkPlaybackSession);
const attach = vi.mocked(attachStream);

// The fatal error callback of the stream attached for the given play session.
function fatalErrorOf(playSessionId: string) {
	const call = attach.mock.calls.find(
		([, session]) =>
			(session as PlaybackSession).playSessionId === playSessionId,
	);
	if (!call) throw new Error(`No stream for ${playSessionId}`);
	return call[2].onFatalError;
}

function makeSession(
	overrides: Partial<PlaybackSession> = {},
): PlaybackSession {
	return {
		playSessionId: "first",
		method: "transcode",
		reasons: ["The audio codec is not supported by this browser."],
		streamType: "hls",
		streamUrl: "/stream/first/master.m3u8?t=tok",
		duration: 3600,
		startPosition: 0,
		media: {
			mediaType: "movie",
			mediaId: 7,
			title: "The Movie",
			subtitle: "2024",
			posterUrl: null,
			backdropUrl: null,
		},
		video: { codec: "hevc", width: 1920, height: 1080, hdrType: "SDR" },
		audioTracks: [
			{
				index: 1,
				language: "eng",
				title: null,
				codec: "eac3",
				channels: 6,
				default: true,
			},
		],
		subtitleTracks: [
			{
				index: 3,
				language: "eng",
				title: null,
				codec: "subrip",
				forced: false,
				default: false,
				external: false,
				url: "/stream/first/subs/3.vtt?t=tok",
			},
		],
		chapters: [],
		selectedAudioIndex: 1,
		selectedSubtitleIndex: null,
		next: null,
		...overrides,
	};
}

function httpError(status: number) {
	return new AxiosError("failed", "ERR_BAD_REQUEST", undefined, undefined, {
		status,
		statusText: "",
		headers: {},
		config: { headers: new AxiosHeaders() },
		data: {},
	});
}

function renderPlayer(props: Partial<Parameters<typeof VideoPlayer>[0]> = {}) {
	const onExit = vi.fn();
	const onNext = vi.fn();
	const utils = render(
		<VideoPlayer
			mediaType="movie"
			mediaId={7}
			onExit={onExit}
			onNext={onNext}
			{...props}
		/>,
	);
	const video = utils.container.querySelector("video") as HTMLVideoElement;
	return { ...utils, onExit, onNext, video };
}

function pressKey(key: string) {
	act(() => {
		fireEvent.keyDown(document.body, { key });
	});
}

beforeAll(() => {
	stubMediaElements();
});

beforeEach(() => {
	createSession.mockReset();
	stopSession.mockClear();
	localStorage.clear();
	volumeStore.set({ volume: 1, muted: false });
});

describe("video player", () => {
	test("opens a session with the start override and shows the title", async () => {
		createSession.mockResolvedValueOnce(makeSession());
		renderPlayer({ startOverride: 90, fileId: 12 });
		expect(await screen.findByText("The Movie")).toBeTruthy();
		expect(createSession).toHaveBeenCalledWith(
			expect.objectContaining({
				mediaType: "movie",
				mediaId: 7,
				fileId: 12,
				startPosition: 90,
				capabilities: expect.objectContaining({ maxHeight: 1080 }),
			}),
		);
	});

	test("play and pause follow the button", async () => {
		createSession.mockResolvedValueOnce(makeSession());
		const { video } = renderPlayer();
		await screen.findByText("The Movie");

		fireEvent.click(screen.getByRole("button", { name: "Play" }));
		expect(video.paused).toBe(false);
		expect(screen.getByRole("button", { name: "Pause" })).toBeTruthy();

		fireEvent.click(screen.getByRole("button", { name: "Pause" }));
		expect(video.paused).toBe(true);
		expect(screen.getByRole("button", { name: "Play" })).toBeTruthy();
	});

	test("a quality change opens a new session at the current position", async () => {
		createSession.mockResolvedValueOnce(makeSession());
		const { video } = renderPlayer();
		await screen.findByText("The Movie");
		video.currentTime = 125;

		createSession.mockResolvedValueOnce(
			makeSession({ playSessionId: "second" }),
		);
		fireEvent.click(
			screen.getByRole("button", { name: "Playback settings" }),
		);
		fireEvent.click(await screen.findByRole("button", { name: "Quality" }));
		const options = screen.getAllByRole("option").map((o) => o.textContent);
		// The source is 1080p, so only lower caps are offered.
		expect(options).toEqual(["Original1080p source", "720p", "480p"]);
		fireEvent.click(screen.getByRole("option", { name: "720p" }));

		await waitFor(() => expect(createSession).toHaveBeenCalledTimes(2));
		expect(createSession.mock.calls[1][0]).toMatchObject({
			maxHeight: 720,
			startPosition: 125,
		});
		await waitFor(() =>
			expect(stopSession).toHaveBeenCalledWith("first", 125),
		);
	});

	test("keyboard shortcuts control playback", async () => {
		createSession.mockResolvedValueOnce(makeSession());
		const requestFullscreen = vi.fn(() => Promise.resolve());
		document.documentElement.requestFullscreen = requestFullscreen;
		const { video } = renderPlayer();
		await screen.findByText("The Movie");

		pressKey(" ");
		expect(video.paused).toBe(false);
		pressKey("k");
		expect(video.paused).toBe(true);

		video.currentTime = 50;
		pressKey("ArrowRight");
		expect(video.currentTime).toBe(60);
		pressKey("ArrowLeft");
		pressKey("ArrowLeft");
		expect(video.currentTime).toBe(40);

		pressKey("ArrowDown");
		expect(volumeStore.getSnapshot().volume).toBeCloseTo(0.95);

		pressKey("m");
		expect(volumeStore.getSnapshot().muted).toBe(true);
		expect(video.muted).toBe(true);

		pressKey("c");
		expect(
			screen
				.getByRole("button", {
					name: "Audio and subtitles, subtitles on",
				})
				.getAttribute("data-state"),
		).toBe("on");

		const moreTitle = () =>
			screen.getByRole("button", { name: "More" }).getAttribute("title");
		pressKey(">");
		expect(moreTitle()).toBe("More, playing at 1.25x");
		pressKey("<");
		pressKey("<");
		expect(moreTitle()).toBe("More, playing at 0.75x");

		pressKey("f");
		expect(requestFullscreen).toHaveBeenCalled();
	});

	test("Escape leaves the player and closes an open menu first", async () => {
		createSession.mockResolvedValueOnce(makeSession());
		const { onExit } = renderPlayer();
		await screen.findByText("The Movie");

		fireEvent.click(screen.getByRole("button", { name: "More" }));
		fireEvent.click(
			await screen.findByRole("menuitem", { name: "Stream info" }),
		);
		expect(
			await screen.findByRole("dialog", { name: "Stream info" }),
		).toBeTruthy();
		expect(screen.getByText("Conversion")).toBeTruthy();
		expect(
			screen.getByText(
				"The audio codec is not supported by this browser.",
			),
		).toBeTruthy();

		pressKey("Escape");
		expect(
			screen.queryByRole("dialog", { name: "Stream info" }),
		).toBeNull();
		expect(onExit).not.toHaveBeenCalled();

		pressKey("Escape");
		expect(onExit).toHaveBeenCalledTimes(1);
	});

	test.each([
		[403, /permission/],
		[409, /server is busy/],
		[404, /no playable file/],
	])("shows a plain message for a %i answer", async (status, message) => {
		createSession.mockRejectedValueOnce(httpError(status));
		renderPlayer();
		const alert = await screen.findByRole("alert");
		expect(alert.textContent).toMatch(message);
	});

	test("offers the next episode", async () => {
		const next = {
			mediaType: "episode" as const,
			mediaId: 22,
			title: "S1E2",
		};
		createSession.mockResolvedValueOnce(
			makeSession({
				media: { ...makeSession().media, mediaType: "episode" },
				next,
			}),
		);
		const { onNext } = renderPlayer({ mediaType: "episode" });
		fireEvent.click(
			await screen.findByRole("button", { name: /Next episode/ }),
		);
		expect(onNext).toHaveBeenCalledWith(next);
	});

	test("an expired session continues in a new session at the same position", async () => {
		attach.mockClear();
		createSession.mockResolvedValueOnce(makeSession());
		const { video } = renderPlayer();
		await screen.findByText("The Movie");
		await waitFor(() => expect(attach).toHaveBeenCalled());
		video.currentTime = 1800;

		checkSession.mockResolvedValueOnce({ kind: "expired" });
		createSession.mockResolvedValueOnce(
			makeSession({ playSessionId: "renewed" }),
		);
		act(() => fatalErrorOf("first")("The session has ended.", 410));

		await waitFor(() => expect(createSession).toHaveBeenCalledTimes(2));
		expect(checkSession).toHaveBeenCalledWith("first", 1800);
		expect(createSession.mock.calls[1][0]).toMatchObject({
			startPosition: 1800,
		});
		await waitFor(() => expect(fatalErrorOf("renewed")).toBeTruthy());
		expect(screen.queryByRole("alert")).toBeNull();
	});

	test("a decode failure restarts the stream once at the same position, then shows the error", async () => {
		attach.mockClear();
		createSession.mockResolvedValueOnce(makeSession());
		const { video } = renderPlayer();
		await screen.findByText("The Movie");
		await waitFor(() => expect(attach).toHaveBeenCalled());
		video.currentTime = 1200;

		createSession.mockResolvedValueOnce(
			makeSession({ playSessionId: "restarted" }),
		);
		act(() =>
			fatalErrorOf("first")(
				"This browser could not decode the stream.",
				undefined,
				"decode",
			),
		);
		await waitFor(() => expect(createSession).toHaveBeenCalledTimes(2));
		expect(createSession.mock.calls[1][0]).toMatchObject({
			startPosition: 1200,
		});
		await waitFor(() => expect(fatalErrorOf("restarted")).toBeTruthy());
		expect(screen.queryByRole("alert")).toBeNull();

		act(() =>
			fatalErrorOf("restarted")(
				"This browser could not decode the stream.",
				undefined,
				"decode",
			),
		);
		expect(
			await screen.findByText(
				"This browser could not decode the stream.",
			),
		).toBeTruthy();
		expect(createSession).toHaveBeenCalledTimes(2);
	});

	test("a session an administrator stopped shows the reason and is not renewed", async () => {
		attach.mockClear();
		createSession.mockResolvedValueOnce(makeSession());
		renderPlayer();
		await screen.findByText("The Movie");
		await waitFor(() => expect(attach).toHaveBeenCalled());

		checkSession.mockResolvedValueOnce({
			kind: "stopped",
			reason: "An administrator stopped this stream.",
		});
		act(() => fatalErrorOf("first")("The session has ended.", 410));

		expect(
			await screen.findByText("An administrator stopped this stream."),
		).toBeTruthy();
		expect(createSession).toHaveBeenCalledTimes(1);
	});

	test("a subtitle turned off stays off when the stream restarts", async () => {
		createSession.mockResolvedValueOnce(
			makeSession({ fileId: 5, selectedSubtitleIndex: 3 }),
		);
		renderPlayer();
		await screen.findByText("The Movie");
		pressKey("c");

		createSession.mockResolvedValueOnce(
			makeSession({ fileId: 5, playSessionId: "second" }),
		);
		fireEvent.click(
			screen.getByRole("button", { name: "Playback settings" }),
		);
		fireEvent.click(await screen.findByRole("button", { name: "Quality" }));
		fireEvent.click(screen.getByRole("option", { name: "720p" }));
		await waitFor(() => expect(createSession).toHaveBeenCalledTimes(2));
		expect(createSession.mock.calls[0][0]).not.toHaveProperty(
			"subtitleStreamIndex",
		);
		expect(createSession.mock.calls[1][0]).toMatchObject({
			maxHeight: 720,
			subtitleStreamIndex: null,
		});
	});

	test("a lost connection reconnects at the same position with growing waits", async () => {
		attach.mockClear();
		createSession.mockResolvedValueOnce(makeSession());
		const { video } = renderPlayer();
		await screen.findByText("The Movie");
		await waitFor(() => expect(attach).toHaveBeenCalled());
		video.currentTime = 900;

		vi.useFakeTimers();
		try {
			checkSession.mockResolvedValueOnce({ kind: "unreachable" });
			await act(async () =>
				fatalErrorOf("first")(
					"The stream stopped loading.",
					undefined,
					"network",
				),
			);
			expect(
				screen.getByText("Connection lost. Reconnecting"),
			).toBeTruthy();
			expect(screen.queryByRole("alert")).toBeNull();

			createSession.mockRejectedValueOnce(
				new AxiosError("Network Error", "ERR_NETWORK"),
			);
			await act(() => vi.advanceTimersByTimeAsync(1000));
			expect(createSession).toHaveBeenCalledTimes(2);
			await act(() => vi.advanceTimersByTimeAsync(1000));
			expect(createSession).toHaveBeenCalledTimes(2);

			createSession.mockResolvedValueOnce(
				makeSession({ playSessionId: "back" }),
			);
			await act(() => vi.advanceTimersByTimeAsync(1000));
			expect(createSession).toHaveBeenCalledTimes(3);
			expect(createSession.mock.calls[2][0]).toMatchObject({
				startPosition: 900,
			});
			expect(
				screen.queryByText("Connection lost. Reconnecting"),
			).toBeNull();
		} finally {
			vi.useRealTimers();
		}
	});

	test("a server that can't be reached is named when playback starts", async () => {
		createSession.mockRejectedValueOnce(
			new AxiosError("Network Error", "ERR_NETWORK"),
		);
		renderPlayer();
		expect(
			await screen.findByText(/The server can't be reached/),
		).toBeTruthy();
	});
});

describe("context menu and stats", () => {
	test("a right click opens the player menu with its actions", async () => {
		createSession.mockResolvedValueOnce(makeSession());
		const { video } = renderPlayer();
		await screen.findByText("The Movie");

		fireEvent.contextMenu(screen.getByTestId("player-surface"), {
			clientX: 200,
			clientY: 150,
		});
		const menu = await screen.findByRole("menu", { name: "Player menu" });
		for (const label of [
			"Stats",
			"Loop",
			"Copy link",
			"Copy link at current time",
			"Keyboard shortcuts",
			"Stream info",
		])
			expect(
				[...menu.querySelectorAll('[role^="menuitem"]')].some((item) =>
					item.textContent?.includes(label),
				),
			).toBe(true);

		fireEvent.click(
			within(menu).getByRole("menuitemcheckbox", { name: "Loop" }),
		);
		expect(video.loop).toBe(true);
		expect(screen.queryByRole("menu", { name: "Player menu" })).toBeNull();

		fireEvent.contextMenu(screen.getByTestId("player-surface"));
		fireEvent.click(
			within(screen.getByRole("menu", { name: "Player menu" })).getByRole(
				"menuitem",
				{ name: /Speed/ },
			),
		);
		fireEvent.click(screen.getByRole("menuitemradio", { name: /^2x/ }));
		expect(
			screen.getByRole("button", { name: "More" }).getAttribute("title"),
		).toBe("More, playing at 2x");

		fireEvent.contextMenu(screen.getByTestId("player-surface"));
		fireEvent.click(
			screen.getByRole("menuitem", { name: /Keyboard shortcuts/ }),
		);
		expect(
			await screen.findByRole("dialog", { name: "Keyboard shortcuts" }),
		).toBeTruthy();
	});

	test("copy link at current time copies the player address with the position", async () => {
		createSession.mockResolvedValueOnce(makeSession());
		const writeText = vi.fn((_text: string) => Promise.resolve());
		Object.defineProperty(navigator, "clipboard", {
			value: { writeText },
			configurable: true,
		});
		const { video } = renderPlayer();
		await screen.findByText("The Movie");
		video.currentTime = 125.6;

		fireEvent.contextMenu(screen.getByTestId("player-surface"));
		fireEvent.click(
			screen.getByRole("menuitem", { name: /Copy link at current time/ }),
		);
		await waitFor(() => expect(writeText).toHaveBeenCalled());
		const copied = new URL(writeText.mock.calls[0][0]);
		expect(copied.pathname).toBe("/play/movie/7");
		expect(copied.searchParams.get("t")).toBe("125");
	});

	test("the stats overlay shows live figures, closes, and is remembered", async () => {
		createSession.mockResolvedValueOnce(makeSession());
		const { unmount } = renderPlayer();
		await screen.findByText("The Movie");

		pressKey("i");
		const overlay = await screen.findByTestId("stats-overlay");
		expect(overlay.textContent).toContain("first");
		await waitFor(() =>
			expect(overlay.textContent).toContain("NVIDIA NVENC"),
		);
		expect(overlay.textContent).toContain("Matroska (MKV)");
		expect(overlay.textContent).toContain("Main 10");
		expect(overlay.textContent).toContain("s ahead");
		for (const section of [
			"Playback",
			"Video",
			"Audio",
			"Network",
			"Server",
		])
			expect(
				within(overlay).getByRole("region", { name: section }),
			).toBeTruthy();
		// A conversion shows in amber with its reasons as chips.
		expect(within(overlay).getByTestId("stats-method").style.color).toBe(
			"rgb(251, 191, 36)",
		);
		expect(overlay.textContent).toContain(
			"The audio codec is not supported by this browser.",
		);
		expect(localStorage.getItem("kinora.player.stats")).toBe("1");
		unmount();

		createSession.mockResolvedValueOnce(makeSession());
		renderPlayer();
		expect(await screen.findByTestId("stats-overlay")).toBeTruthy();
		fireEvent.click(screen.getByRole("button", { name: "Close stats" }));
		expect(screen.queryByTestId("stats-overlay")).toBeNull();
		expect(localStorage.getItem("kinora.player.stats")).toBeNull();
	});
});

describe("music while video plays", () => {
	function MusicThenVideo() {
		const player = useMusicPlayer();
		const [video, setVideo] = useState(false);
		return (
			<>
				<button
					onClick={() =>
						player.playQueue([
							{ id: 31, title: "Song", artist: "Band" },
						])
					}
				>
					start music
				</button>
				<button onClick={() => setVideo(true)}>start video</button>
				{video ? (
					<VideoPlayer
						mediaType="movie"
						mediaId={7}
						onExit={() => {}}
						onNext={() => {}}
					/>
				) : null}
			</>
		);
	}

	test("starting a video ends the music session and does not resume it", async () => {
		createSession.mockImplementation(async (request) =>
			request.mediaType === "track"
				? makeSession({
						playSessionId: "music",
						method: "direct",
						streamType: "file",
						streamUrl: "/stream/music/file?t=tok",
						video: null,
					})
				: makeSession(),
		);
		const utils = render(
			<MusicPlayerProvider>
				<MusicThenVideo />
			</MusicPlayerProvider>,
		);
		const audio = utils.container.querySelector(
			"audio",
		) as HTMLAudioElement;
		fireEvent.click(screen.getByText("start music"));
		await waitFor(() => expect(audio.paused).toBe(false));
		audio.currentTime = 12;

		fireEvent.click(screen.getByText("start video"));
		await waitFor(() =>
			expect(stopSession).toHaveBeenCalledWith("music", 12),
		);
		expect(audio.paused).toBe(true);
		await waitFor(() =>
			expect(
				createSession.mock.calls.some(
					([request]) => request.mediaType === "movie",
				),
			).toBe(true),
		);
		const trackSessions = createSession.mock.calls.filter(
			([request]) => request.mediaType === "track",
		);
		expect(trackSessions).toHaveLength(1);
		expect(audio.paused).toBe(true);
	});
});

describe("control bar", () => {
	test("the play button swaps between play and pause with playback", async () => {
		createSession.mockResolvedValueOnce(makeSession());
		const { video } = renderPlayer();
		await screen.findByText("The Movie");
		const play = screen.getByRole("button", { name: "Play" });
		expect(
			play.querySelector("[data-icon]")?.getAttribute("data-icon"),
		).toBe("play");
		fireEvent.click(play);
		expect(video.paused).toBe(false);
		const pause = screen.getByRole("button", { name: "Pause" });
		expect(
			pause.querySelector("[data-icon]")?.getAttribute("data-icon"),
		).toBe("pause");
		fireEvent.click(pause);
		expect(video.paused).toBe(true);
		expect(screen.getByRole("button", { name: "Play" })).toBeTruthy();
	});

	test("More holds listen mode, bookmarks, speed, stream info and stats", async () => {
		createSession.mockResolvedValueOnce(makeSession());
		renderPlayer();
		await screen.findByText("The Movie");
		fireEvent.click(screen.getByRole("button", { name: "More" }));
		const menu = screen.getByRole("menu", { name: "More" });
		expect(
			within(menu).getByRole("menuitemcheckbox", { name: "Listen mode" }),
		).toBeTruthy();
		expect(
			within(menu).getByRole("menuitem", {
				name: "Bookmark this moment",
			}),
		).toBeTruthy();
		expect(
			within(menu).getByRole("menuitem", { name: /Speed\s*1x/ }),
		).toBeTruthy();
		expect(
			within(menu).getByRole("menuitem", { name: "Stream info" }),
		).toBeTruthy();
		expect(
			within(menu).getByRole("menuitemcheckbox", { name: /Stats/ }),
		).toBeTruthy();
		expect(
			screen.queryByRole("button", { name: "Listen mode" }),
		).toBeNull();
		expect(screen.queryByRole("button", { name: "Bookmarks" })).toBeNull();
	});

	test("Watch elsewhere offers another device and picture in picture", async () => {
		Object.defineProperty(document, "pictureInPictureEnabled", {
			configurable: true,
			value: true,
		});
		try {
			createSession.mockResolvedValueOnce(makeSession());
			renderPlayer();
			await screen.findByText("The Movie");
			fireEvent.click(
				screen.getByRole("button", { name: "Watch elsewhere" }),
			);
			const menu = await screen.findByRole("menu", {
				name: "Watch elsewhere",
			});
			expect(
				within(menu).getByRole("menuitem", {
					name: /Play on another device/,
				}),
			).toBeTruthy();
			expect(
				within(menu).getByRole("menuitem", {
					name: "Picture in picture",
				}),
			).toBeTruthy();
		} finally {
			delete (document as { pictureInPictureEnabled?: boolean })
				.pictureInPictureEnabled;
		}
	});

	test("the stall spinner waits out a short grace period", async () => {
		createSession.mockResolvedValueOnce(makeSession());
		const { container, video } = renderPlayer();
		await screen.findByText("The Movie");
		act(() => {
			void video.play();
			video.dispatchEvent(new Event("playing"));
		});
		const spinner = () => container.querySelector(".animate-spin.w-12");
		// The start up spinner fades once playback runs.
		await waitFor(() => expect(spinner()).toBeNull());
		act(() => {
			video.dispatchEvent(new Event("waiting"));
		});
		expect(spinner()).toBeNull();
		await waitFor(() => expect(spinner()).not.toBeNull(), {
			timeout: 2000,
		});
		act(() => {
			video.dispatchEvent(new Event("playing"));
		});
		await waitFor(() => expect(spinner()).toBeNull());
	});
});
