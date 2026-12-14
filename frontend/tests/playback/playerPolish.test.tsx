import {
	act,
	fireEvent,
	render,
	renderHook,
	screen,
	waitFor,
	within,
} from "@testing-library/react";
import { beforeAll, beforeEach, describe, expect, test, vi } from "vitest";
import VideoPlayer from "@/components/player/VideoPlayer";
import { seekLabel, volumeLabel } from "@/components/player/ActionFeedback";
import { useHeldValue, usePresence } from "@/components/player/usePresence";
import {
	createPlaybackSession,
	saveShowPreferences,
	type PlaybackSession,
} from "@/lib/api/playback";
import { volumeStore } from "@/lib/playback/volumeStore";
import { stubMediaElements } from "./mediaElementStub";

vi.mock("@/lib/api/playback", async (importOriginal) => {
	const actual = await importOriginal<typeof import("@/lib/api/playback")>();
	return {
		...actual,
		createPlaybackSession: vi.fn(),
		stopPlaybackSession: vi.fn(() => Promise.resolve()),
		reportProgress: vi.fn(() => Promise.resolve()),
		saveShowPreferences: vi.fn(async () => ({})),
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
vi.mock("@/lib/api/watch", async (importOriginal) => {
	const actual = await importOriginal<typeof import("@/lib/api/watch")>();
	return { ...actual, getActiveProfile: vi.fn(async () => null) };
});

const createSession = vi.mocked(createPlaybackSession);
const saveShow = vi.mocked(saveShowPreferences);

function episodeSession(
	overrides: Partial<PlaybackSession> = {},
): PlaybackSession {
	return {
		playSessionId: "first",
		method: "direct",
		reasons: [],
		streamType: "file",
		streamUrl: "/stream/first/file?t=tok",
		duration: 3600,
		startPosition: 0,
		media: {
			mediaType: "episode",
			mediaId: 41,
			title: "The Episode",
			subtitle: "The Show S1E1",
			posterUrl: null,
			backdropUrl: null,
		},
		video: { codec: "h264", width: 1920, height: 1080, hdrType: "SDR" },
		audioTracks: [
			{
				index: 1,
				language: "eng",
				title: null,
				codec: "aac",
				channels: 2,
				default: true,
			},
			{
				index: 2,
				language: "jpn",
				title: null,
				codec: "aac",
				channels: 2,
				default: false,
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
				hearingImpaired: true,
			},
		],
		chapters: [],
		selectedAudioIndex: 1,
		selectedSubtitleIndex: null,
		next: null,
		autoplayNext: true,
		showPreferences: {
			showType: "show",
			showId: 9,
			autoplayNext: null,
			profileAutoplayNext: true,
			effectiveAutoplayNext: true,
			audioLanguage: null,
			subtitle: null,
		},
		...overrides,
	};
}

async function renderPlayer(session = episodeSession()) {
	createSession.mockResolvedValueOnce(session);
	const utils = render(
		<VideoPlayer
			mediaType={session.media.mediaType}
			mediaId={session.media.mediaId}
			onExit={vi.fn()}
			onNext={vi.fn()}
		/>,
	);
	await screen.findByText(session.media.title);
	const video = utils.container.querySelector("video") as HTMLVideoElement;
	return { ...utils, video };
}

function pressKey(key: string) {
	act(() => {
		fireEvent.keyDown(document.body, { key });
	});
}

function feedbackText(): string | null {
	return screen.queryByTestId("action-feedback")?.textContent ?? null;
}

beforeAll(() => {
	stubMediaElements();
});

beforeEach(() => {
	createSession.mockReset();
	saveShow.mockClear();
	localStorage.clear();
	volumeStore.set({ volume: 1, muted: false });
});

describe("labels", () => {
	test("seek and volume labels", () => {
		expect(seekLabel(10)).toBe("+10 s");
		expect(seekLabel(-30)).toBe("-30 s");
		expect(volumeLabel(0.45, false)).toBe("45%");
		expect(volumeLabel(0.45, true)).toBe("Muted");
	});
});

describe("presence", () => {
	test("stays mounted while it fades out and unmounts after", async () => {
		vi.useFakeTimers();
		try {
			const { result, rerender } = renderHook(
				({ open }) => usePresence(open, 200),
				{ initialProps: { open: false } },
			);
			expect(result.current).toEqual({ mounted: false, visible: false });
			rerender({ open: true });
			expect(result.current.mounted).toBe(true);
			act(() => {
				vi.advanceTimersByTime(20);
			});
			expect(result.current.visible).toBe(true);
			rerender({ open: false });
			expect(result.current).toEqual({ mounted: true, visible: false });
			act(() => {
				vi.advanceTimersByTime(250);
			});
			expect(result.current.mounted).toBe(false);
		} finally {
			vi.useRealTimers();
		}
	});

	test("holds the last value while it fades out", () => {
		const { result, rerender } = renderHook(
			({ value }) => useHeldValue(value, (item) => item.id),
			{ initialProps: { value: { id: 1 } as { id: number } | null } },
		);
		rerender({ value: { id: 2 } });
		rerender({ value: null });
		expect(result.current).toEqual({ id: 2 });
	});
});

describe("seek and action feedback", () => {
	test("arrow keys add up in one notice with the target time", async () => {
		const { video } = await renderPlayer();
		video.currentTime = 100;
		pressKey("ArrowRight");
		expect(feedbackText()).toBe("+10 s");
		pressKey("ArrowRight");
		expect(video.currentTime).toBe(120);
		expect(feedbackText()).toBe("+20 s");
		pressKey("ArrowLeft");
		expect(feedbackText()).toBe("-10 s");
	});

	test("a rewind at the start counts only the distance it moved", async () => {
		const { video } = await renderPlayer();
		video.currentTime = 4;
		pressKey("ArrowLeft");
		expect(video.currentTime).toBe(0);
		expect(feedbackText()).toBe("-4 s");
		pressKey("ArrowLeft");
		pressKey("ArrowLeft");
		expect(feedbackText()).toBe("-4 s");
	});

	test("a rewind shows on the left and a skip forward on the right", async () => {
		const { video } = await renderPlayer();
		video.currentTime = 100;
		pressKey("ArrowLeft");
		expect(
			screen.getByTestId("action-feedback").getAttribute("data-side"),
		).toBe("left");
		pressKey("ArrowRight");
		expect(
			screen.getByTestId("action-feedback").getAttribute("data-side"),
		).toBe("right");
	});

	test("a seek notice has no box and a volume notice keeps one", async () => {
		const { video } = await renderPlayer();
		video.currentTime = 100;
		const boxed = () =>
			screen
				.getByTestId("action-feedback")
				.querySelector("[data-boxed]")
				?.getAttribute("data-boxed");
		pressKey("ArrowRight");
		expect(boxed()).toBe("false");
		pressKey("ArrowDown");
		expect(boxed()).toBe("true");
	});

	test("the skip buttons show their seconds and the notice", async () => {
		const { video } = await renderPlayer();
		video.currentTime = 30;
		const back = screen.getByRole("button", { name: "Back 10 seconds" });
		expect(back.textContent).toBe("10");
		fireEvent.click(back);
		expect(video.currentTime).toBe(20);
		expect(feedbackText()).toBe("-10 s");
	});

	test("volume, mute and speed show a notice, play and pause do not", async () => {
		await renderPlayer();
		pressKey("ArrowDown");
		expect(feedbackText()).toBe("95%");
		pressKey("m");
		expect(feedbackText()).toBe("Muted");
		pressKey("k");
		expect(feedbackText()).toBe("Muted");
		pressKey("k");
		expect(feedbackText()).toBe("Muted");
		expect(screen.queryByText("Play")).toBeNull();
		expect(screen.queryByText("Pause")).toBeNull();

		fireEvent.click(screen.getByRole("button", { name: "More" }));
		const menu = await screen.findByRole("menu", { name: "More" });
		fireEvent.click(within(menu).getByRole("menuitem", { name: /Speed/ }));
		fireEvent.click(
			within(menu).getByRole("menuitemradio", { name: /1\.5x/ }),
		);
		expect(feedbackText()).toBe("Speed 1.5x");
		expect(
			screen.getByRole("button", { name: "More" }).getAttribute("title"),
		).toBe("More, playing at 1.5x");
	});

	test("the notice fades out", async () => {
		await renderPlayer();
		pressKey("ArrowUp");
		expect(feedbackText()).toBe("100%");
		await waitFor(() => expect(feedbackText()).toBeNull(), {
			timeout: 2000,
		});
	});
});

describe("touch", () => {
	function surface() {
		const element = screen.getByTestId("player-surface");
		element.getBoundingClientRect = () =>
			({ left: 0, top: 0, width: 300, height: 200 }) as DOMRect;
		return element;
	}

	function tap(element: HTMLElement, clientX: number) {
		fireEvent.pointerDown(element, { clientX, pointerType: "touch" });
		fireEvent.pointerUp(element, { clientX, pointerType: "touch" });
		fireEvent.click(element, { clientX });
	}

	test("double taps on the sides seek and keep adding", async () => {
		const { video } = await renderPlayer();
		video.currentTime = 60;
		const target = surface();
		tap(target, 280);
		tap(target, 280);
		expect(video.currentTime).toBe(70);
		expect(feedbackText()).toBe("+10 s");
		tap(target, 280);
		expect(video.currentTime).toBe(80);
		expect(feedbackText()).toBe("+20 s");

		tap(target, 10);
		tap(target, 10);
		expect(video.currentTime).toBe(70);
		expect(feedbackText()).toBe("-10 s");
		// Taps never toggle playback.
		expect(video.paused).toBe(true);
	});

	test("a single tap toggles the controls", async () => {
		const { video, container } = await renderPlayer();
		act(() => {
			void video.play();
		});
		const topBar = container
			.querySelector("h1")!
			.closest(".kinora-player-fade") as HTMLElement;
		expect(topBar.style.opacity).toBe("1");
		tap(surface(), 150);
		expect(topBar.style.opacity).toBe("0");
		tap(surface(), 150);
		await waitFor(() => expect(topBar.style.opacity).toBe("1"));
		expect(video.paused).toBe(false);
	});

	// Longer than the time a touch must rest on the picture to count as a hold.
	const HOLD_WAIT_MS = 700;

	test("holding the picture plays at 2x until the finger lifts", async () => {
		const { video } = await renderPlayer();
		act(() => {
			void video.play();
		});
		pressKey(">");
		const speedBefore = video.playbackRate;
		expect(speedBefore).not.toBe(2);
		const target = surface();
		const timeBefore = video.currentTime;

		vi.useFakeTimers();
		try {
			fireEvent.pointerDown(target, {
				clientX: 150,
				clientY: 100,
				pointerType: "touch",
			});
			expect(screen.queryByTestId("hold-speed")).toBeNull();
			act(() => {
				vi.advanceTimersByTime(HOLD_WAIT_MS);
			});
			expect(video.playbackRate).toBe(2);
			expect(screen.getByTestId("hold-speed").textContent).toBe("2x");

			fireEvent.pointerUp(target, {
				clientX: 150,
				clientY: 100,
				pointerType: "touch",
			});
		} finally {
			vi.useRealTimers();
		}
		// The speed chosen before the hold comes back, and lifting is not a tap or a seek.
		expect(video.playbackRate).toBe(speedBefore);
		expect(screen.queryByTestId("hold-speed")).toBeNull();
		expect(video.currentTime).toBe(timeBefore);
		expect(video.paused).toBe(false);
	});

	test("a touch that moves or lifts early is not a hold", async () => {
		const { video } = await renderPlayer();
		act(() => {
			void video.play();
		});
		const target = surface();
		vi.useFakeTimers();
		try {
			fireEvent.pointerDown(target, {
				clientX: 150,
				clientY: 100,
				pointerType: "touch",
			});
			fireEvent.pointerMove(target, {
				clientX: 150,
				clientY: 160,
				pointerType: "touch",
			});
			act(() => {
				vi.advanceTimersByTime(HOLD_WAIT_MS);
			});
			expect(video.playbackRate).toBe(1);
			expect(screen.queryByTestId("hold-speed")).toBeNull();
		} finally {
			vi.useRealTimers();
		}
	});

	test("a paused video does not speed up when held", async () => {
		const { video } = await renderPlayer();
		expect(video.paused).toBe(true);
		const target = surface();
		vi.useFakeTimers();
		try {
			fireEvent.pointerDown(target, {
				clientX: 150,
				clientY: 100,
				pointerType: "touch",
			});
			act(() => {
				vi.advanceTimersByTime(HOLD_WAIT_MS);
			});
			expect(video.playbackRate).toBe(1);
			expect(screen.queryByTestId("hold-speed")).toBeNull();
		} finally {
			vi.useRealTimers();
		}
	});
});

describe("show preferences", () => {
	test("the autoplay switch and track changes are remembered for the show", async () => {
		await renderPlayer();
		fireEvent.click(
			screen.getByRole("button", { name: "Playback settings" }),
		);
		const autoplay = await screen.findByRole("switch", {
			name: /Autoplay next episode for this show/,
		});
		expect(autoplay.getAttribute("aria-checked")).toBe("true");
		fireEvent.click(autoplay);
		expect(saveShow).toHaveBeenCalledWith("show", 9, {
			autoplayNext: false,
		});
		expect(
			screen
				.getByRole("switch", {
					name: /Autoplay next episode for this show/,
				})
				.getAttribute("aria-checked"),
		).toBe("false");

		pressKey("Escape");
		pressKey("c");
		expect(saveShow).toHaveBeenLastCalledWith("show", 9, {
			subtitle: {
				enabled: true,
				language: "eng",
				forced: false,
				hearingImpaired: true,
			},
		});

		createSession.mockResolvedValueOnce(
			episodeSession({ playSessionId: "second", selectedAudioIndex: 2 }),
		);
		fireEvent.click(
			screen.getByRole("button", { name: /^Audio and subtitles, / }),
		);
		fireEvent.click(await screen.findByRole("tab", { name: "Audio" }));
		const audio = screen.getByRole("radiogroup", { name: "Audio track" });
		fireEvent.click(within(audio).getByRole("radio", { name: /Japanese/ }));
		expect(saveShow).toHaveBeenLastCalledWith("show", 9, {
			audioLanguage: "jpn",
		});
	});

	test("movies have no autoplay switch and save nothing", async () => {
		await renderPlayer(
			episodeSession({
				media: {
					mediaType: "movie",
					mediaId: 7,
					title: "The Movie",
					subtitle: null,
					posterUrl: null,
					backdropUrl: null,
				},
				showPreferences: null,
			}),
		);
		fireEvent.click(
			screen.getByRole("button", { name: "Playback settings" }),
		);
		expect(screen.queryByRole("switch")).toBeNull();
		pressKey("c");
		expect(saveShow).not.toHaveBeenCalled();
	});
});
