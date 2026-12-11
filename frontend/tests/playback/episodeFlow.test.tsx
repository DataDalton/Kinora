import {
	act,
	fireEvent,
	render,
	screen,
	waitFor,
} from "@testing-library/react";
import {
	afterEach,
	beforeAll,
	beforeEach,
	describe,
	expect,
	test,
	vi,
} from "vitest";
import VideoPlayer from "@/components/player/VideoPlayer";
import {
	createPlaybackSession,
	type PlaybackSession,
} from "@/lib/api/playback";
import { getActiveProfile, type ViewerProfile } from "@/lib/api/watch";
import {
	autoplayStreak,
	setAutoplayStreak,
	UP_NEXT_COUNTDOWN_SECONDS,
} from "@/lib/playback/markers";
import { volumeStore } from "@/lib/playback/volumeStore";
import type { RemoteState } from "@/lib/remote/types";
import { stubMediaElements } from "./mediaElementStub";
import {
	PresenceWrapper,
	acceptHello,
	makePresence,
	sendCommand,
	type FakeTransport,
} from "../remote/remoteSupport";

vi.mock("@/lib/api/playback", async (importOriginal) => {
	const actual = await importOriginal<typeof import("@/lib/api/playback")>();
	return {
		...actual,
		createPlaybackSession: vi.fn(),
		stopPlaybackSession: vi.fn(() => Promise.resolve()),
		reportProgress: vi.fn(() => Promise.resolve()),
	};
});
vi.mock("@/lib/api/watch", async (importOriginal) => {
	const actual = await importOriginal<typeof import("@/lib/api/watch")>();
	return { ...actual, getActiveProfile: vi.fn() };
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
const activeProfile = vi.mocked(getActiveProfile);

const NEXT = { mediaType: "episode" as const, mediaId: 8, title: "S1E2 Two" };

function episodeSession(
	overrides: Partial<PlaybackSession> = {},
): PlaybackSession {
	return {
		playSessionId: "first",
		method: "direct",
		reasons: [],
		streamType: "file",
		streamUrl: "/stream/first/file?t=tok",
		duration: 1500,
		startPosition: 0,
		media: {
			mediaType: "episode",
			mediaId: 7,
			title: "Pilot",
			subtitle: "Show S1E1",
			posterUrl: null,
			backdropUrl: "https://image.example/backdrop.jpg",
		},
		video: { codec: "h264", width: 1920, height: 1080, hdrType: "SDR" },
		audioTracks: [],
		subtitleTracks: [],
		chapters: [],
		markers: [
			{ kind: "recap", start: 0, end: 40 },
			{ kind: "intro", start: 60, end: 150 },
			{ kind: "credits", start: 1400, end: 1500 },
		],
		selectedAudioIndex: null,
		selectedSubtitleIndex: null,
		next: NEXT,
		autoplayNext: true,
		...overrides,
	};
}

function profile(overrides: Partial<ViewerProfile> = {}): ViewerProfile {
	return {
		id: 1,
		name: "Sam",
		avatar: "smile",
		color: "#3b82f6",
		hasPin: false,
		isKids: false,
		maxAge: null,
		dailyMinutes: null,
		bedtimeStart: null,
		bedtimeEnd: null,
		autoplayNext: true,
		autoSkipIntro: false,
		autoSkipCredits: false,
		stillWatchingAfter: 3,
		ambientMode: false,
		spoilerFree: false,
		cinemaTrailers: 0,
		startInWatchMode: false,
		audioLanguage: null,
		subtitleLanguage: null,
		subtitleStyle: {
			size: "medium",
			color: "#ffffff",
			background: "shadow",
			position: "bottom",
		},
		active: true,
		...overrides,
	};
}

async function renderPlayer(session: PlaybackSession = episodeSession()) {
	createSession.mockResolvedValueOnce(session);
	const onExit = vi.fn();
	const onNext = vi.fn();
	const utils = render(
		<VideoPlayer
			mediaType="episode"
			mediaId={7}
			onExit={onExit}
			onNext={onNext}
		/>,
	);
	await screen.findByText("Pilot");
	// The profile is read only for items with markers or a next item.
	if (session.next || session.markers?.length) {
		await waitFor(() => expect(activeProfile).toHaveBeenCalled());
		await act(async () => {
			await activeProfile.mock.results[0].value;
		});
	} else expect(activeProfile).not.toHaveBeenCalled();
	const video = utils.container.querySelector("video") as HTMLVideoElement;
	return { ...utils, video, onExit, onNext };
}

// Moves the video to a position and fires the timeupdate the browser would.
function playAt(video: HTMLVideoElement, seconds: number) {
	act(() => {
		video.currentTime = seconds;
		fireEvent(video, new Event("timeupdate"));
	});
}

function startPlaying(video: HTMLVideoElement) {
	act(() => {
		void video.play();
	});
}

function advanceSeconds(seconds: number) {
	for (let index = 0; index < seconds; index++) {
		act(() => {
			vi.advanceTimersByTime(1000);
		});
	}
}

beforeAll(() => {
	stubMediaElements();
});

beforeEach(() => {
	createSession.mockReset();
	activeProfile.mockReset();
	activeProfile.mockResolvedValue(profile());
	localStorage.clear();
	sessionStorage.clear();
	volumeStore.set({ volume: 1, muted: false });
	window.requestAnimationFrame = (callback) =>
		window.setTimeout(() => callback(0), 0);
	window.cancelAnimationFrame = (handle) => window.clearTimeout(handle);
});

afterEach(() => {
	vi.useRealTimers();
});

describe("skip buttons", () => {
	test("show during the recap and intro, take focus and jump to the end", async () => {
		const { video } = await renderPlayer();
		playAt(video, 10);
		const recap = screen.getByRole("button", { name: "Skip recap" });
		await waitFor(() => expect(document.activeElement).toBe(recap));

		playAt(video, 45);
		expect(screen.queryByRole("button", { name: /^Skip/ })).toBeNull();

		playAt(video, 70);
		fireEvent.click(screen.getByRole("button", { name: "Skip intro" }));
		expect(video.currentTime).toBe(150);
		expect(screen.queryByRole("button", { name: "Skip intro" })).toBeNull();
	});

	test("Skip credits shows without a next episode", async () => {
		const { video } = await renderPlayer(episodeSession({ next: null }));
		playAt(video, 1450);
		fireEvent.click(screen.getByRole("button", { name: "Skip credits" }));
		expect(video.currentTime).toBe(1500);
	});

	test("files without markers show no skip button", async () => {
		const { video } = await renderPlayer(
			episodeSession({ markers: undefined, next: null }),
		);
		playAt(video, 70);
		expect(screen.queryByRole("button", { name: /^Skip/ })).toBeNull();
	});

	test("the profile's auto skip jumps past intros once", async () => {
		activeProfile.mockResolvedValue(profile({ autoSkipIntro: true }));
		const { video } = await renderPlayer();
		playAt(video, 65);
		expect(video.currentTime).toBe(150);

		playAt(video, 70);
		expect(video.currentTime).toBe(70);
		expect(screen.getByRole("button", { name: "Skip intro" })).toBeTruthy();
	});

	test("auto skip credits starts the next episode", async () => {
		activeProfile.mockResolvedValue(profile({ autoSkipCredits: true }));
		const { video, onNext } = await renderPlayer();
		playAt(video, 1401);
		expect(onNext).toHaveBeenCalledWith(NEXT);
	});
});

describe("next episode card", () => {
	test("appears at the credits, counts down and plays the next episode", async () => {
		const { video, onNext } = await renderPlayer();
		startPlaying(video);
		playAt(video, 1399);
		expect(screen.queryByRole("region", { name: "Up next" })).toBeNull();

		vi.useFakeTimers({
			toFake: [
				"setTimeout",
				"clearTimeout",
				"setInterval",
				"clearInterval",
			],
		});
		playAt(video, 1400);
		const card = screen.getByRole("region", { name: "Up next" });
		expect(card.textContent).toContain("S1E2 Two");
		expect(card.textContent).toContain(
			`Up next in ${UP_NEXT_COUNTDOWN_SECONDS} seconds`,
		);
		expect(card.querySelector("img")?.getAttribute("src")).toBe(
			"https://image.example/backdrop.jpg",
		);
		// The card offers the next episode, so the credits skip button stays away.
		expect(
			screen.queryByRole("button", { name: "Skip credits" }),
		).toBeNull();

		advanceSeconds(UP_NEXT_COUNTDOWN_SECONDS - 1);
		expect(card.textContent).toContain("Up next in 1 second");
		expect(onNext).not.toHaveBeenCalled();
		advanceSeconds(1);
		expect(onNext).toHaveBeenCalledWith(NEXT);
		expect(autoplayStreak()).toBe(1);
	});

	test("Play now starts at once and a pause holds the countdown", async () => {
		const { video, onNext } = await renderPlayer();
		startPlaying(video);
		vi.useFakeTimers({
			toFake: [
				"setTimeout",
				"clearTimeout",
				"setInterval",
				"clearInterval",
			],
		});
		playAt(video, 1410);
		advanceSeconds(3);
		act(() => video.pause());
		advanceSeconds(30);
		expect(onNext).not.toHaveBeenCalled();
		expect(
			screen.getByRole("region", { name: "Up next" }).textContent,
		).toContain(`Up next in ${UP_NEXT_COUNTDOWN_SECONDS - 3} seconds`);

		fireEvent.click(screen.getByRole("button", { name: "Play now" }));
		expect(onNext).toHaveBeenCalledWith(NEXT);
		expect(autoplayStreak()).toBe(0);
	});

	test("Cancel and Escape hide the card and stop the countdown", async () => {
		const { video, onNext, onExit } = await renderPlayer();
		startPlaying(video);
		vi.useFakeTimers({
			toFake: [
				"setTimeout",
				"clearTimeout",
				"setInterval",
				"clearInterval",
			],
		});
		playAt(video, 1400);
		fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
		expect(screen.queryByRole("region", { name: "Up next" })).toBeNull();
		advanceSeconds(UP_NEXT_COUNTDOWN_SECONDS + 2);
		expect(onNext).not.toHaveBeenCalled();
		expect(
			screen.getByRole("button", { name: "Skip credits" }),
		).toBeTruthy();

		// Seeking back before the credits shows the card again when they return.
		playAt(video, 1200);
		playAt(video, 1405);
		expect(screen.getByRole("region", { name: "Up next" })).toBeTruthy();
		act(() => {
			fireEvent.keyDown(document.body, { key: "Escape" });
		});
		expect(screen.queryByRole("region", { name: "Up next" })).toBeNull();
		expect(onExit).not.toHaveBeenCalled();
	});

	test("without a credits marker the card appears near the end", async () => {
		const { video } = await renderPlayer(episodeSession({ markers: [] }));
		playAt(video, 1460);
		expect(screen.queryByRole("region", { name: "Up next" })).toBeNull();
		playAt(video, 1471);
		expect(screen.getByRole("region", { name: "Up next" })).toBeTruthy();
	});

	test("profiles without autoplay get the card without a countdown", async () => {
		const { video, onNext } = await renderPlayer(
			episodeSession({ autoplayNext: false }),
		);
		startPlaying(video);
		vi.useFakeTimers({
			toFake: [
				"setTimeout",
				"clearTimeout",
				"setInterval",
				"clearInterval",
			],
		});
		playAt(video, 1400);
		const card = screen.getByRole("region", { name: "Up next" });
		expect(card.textContent).not.toContain("seconds");
		advanceSeconds(UP_NEXT_COUNTDOWN_SECONDS + 5);
		expect(onNext).not.toHaveBeenCalled();
	});

	test("movies without a next item show no card", async () => {
		const { video } = await renderPlayer(
			episodeSession({ next: null, markers: [] }),
		);
		playAt(video, 1490);
		expect(screen.queryByRole("region", { name: "Up next" })).toBeNull();
	});
});

describe("still watching", () => {
	test("asks after the profile's count of episodes in a row", async () => {
		activeProfile.mockResolvedValue(profile({ stillWatchingAfter: 2 }));
		setAutoplayStreak(2);
		const { video, onNext } = await renderPlayer();
		startPlaying(video);
		vi.useFakeTimers({
			toFake: [
				"setTimeout",
				"clearTimeout",
				"setInterval",
				"clearInterval",
			],
		});
		playAt(video, 1400);
		advanceSeconds(UP_NEXT_COUNTDOWN_SECONDS);
		expect(onNext).not.toHaveBeenCalled();
		expect(
			screen.getByRole("dialog", { name: "Are you still watching?" }),
		).toBeTruthy();
		expect(video.paused).toBe(true);

		fireEvent.click(screen.getByRole("button", { name: "Keep watching" }));
		expect(onNext).toHaveBeenCalledWith(NEXT);
		expect(autoplayStreak()).toBe(0);
	});

	test("Stop watching leaves the player and Escape keeps the current episode", async () => {
		activeProfile.mockResolvedValue(profile({ stillWatchingAfter: 1 }));
		setAutoplayStreak(1);
		const { video, onExit } = await renderPlayer();
		startPlaying(video);
		vi.useFakeTimers({
			toFake: [
				"setTimeout",
				"clearTimeout",
				"setInterval",
				"clearInterval",
			],
		});
		playAt(video, 1400);
		advanceSeconds(UP_NEXT_COUNTDOWN_SECONDS);
		act(() => {
			fireEvent.keyDown(document.body, { key: "Escape" });
		});
		expect(
			screen.queryByRole("dialog", { name: "Are you still watching?" }),
		).toBeNull();
		expect(onExit).not.toHaveBeenCalled();
	});

	test("a key press or tap resets the count and zero never asks", async () => {
		setAutoplayStreak(5);
		activeProfile.mockResolvedValue(profile({ stillWatchingAfter: 0 }));
		const { video, onNext } = await renderPlayer();
		startPlaying(video);
		vi.useFakeTimers({
			toFake: [
				"setTimeout",
				"clearTimeout",
				"setInterval",
				"clearInterval",
			],
		});
		playAt(video, 1400);
		advanceSeconds(UP_NEXT_COUNTDOWN_SECONDS);
		expect(onNext).toHaveBeenCalledWith(NEXT);
		expect(autoplayStreak()).toBe(6);

		fireEvent.pointerDown(document.body);
		expect(autoplayStreak()).toBe(0);
		setAutoplayStreak(2);
		fireEvent.keyDown(document.body, { key: "x" });
		expect(autoplayStreak()).toBe(0);
	});
});

describe("remote view of the controlled player", () => {
	function lastState(transport: FakeTransport): RemoteState {
		return transport.ofType("device_state").at(-1)?.state as RemoteState;
	}

	test("reports the skip button and the card and follows cancelNext", async () => {
		const { presence, transport } = makePresence();
		createSession.mockResolvedValueOnce(episodeSession());
		const utils = render(
			<PresenceWrapper presence={presence}>
				<VideoPlayer
					mediaType="episode"
					mediaId={7}
					onExit={() => {}}
					onNext={() => {}}
				/>
			</PresenceWrapper>,
		);
		await screen.findByText("Pilot");
		acceptHello(transport);
		const video = utils.container.querySelector(
			"video",
		) as HTMLVideoElement;

		playAt(video, 70);
		await waitFor(() =>
			expect(lastState(transport).skip).toEqual({
				kind: "intro",
				end: 150,
			}),
		);
		act(() => sendCommand(transport, { command: "seek", position: 150 }));
		expect(video.currentTime).toBe(150);

		playAt(video, 1400);
		await waitFor(() =>
			expect(lastState(transport).upNext).toMatchObject({
				title: "S1E2 Two",
				imageUrl: "https://image.example/backdrop.jpg",
				secondsLeft: UP_NEXT_COUNTDOWN_SECONDS,
			}),
		);
		act(() => sendCommand(transport, { command: "cancelNext" }));
		expect(screen.queryByRole("region", { name: "Up next" })).toBeNull();
		await waitFor(() => expect(lastState(transport).upNext).toBeNull());
	});
});
