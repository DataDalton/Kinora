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
import MusicPlayerBar from "@/components/player/MusicPlayerBar";
import { memo, useEffect } from "react";
import {
	MusicPlayerProvider,
	useMusicPlayer,
	useMusicProgress,
	type MusicTrack,
} from "@/components/player/MusicPlayerContext";
import {
	createPlaybackSession,
	stopPlaybackSession,
	type PlaybackSession,
} from "@/lib/api/playback";
import { useMusicOptions } from "@/components/player/musicOptions";
import { stubMediaElements } from "./mediaElementStub";

vi.mock("@/lib/api/playback", async (importOriginal) => {
	const actual = await importOriginal<typeof import("@/lib/api/playback")>();
	return {
		...actual,
		createPlaybackSession: vi.fn(),
		stopPlaybackSession: vi.fn(() => Promise.resolve()),
		reportProgress: vi.fn(() => Promise.resolve()),
	};
});
vi.mock("@/lib/playback/capabilities", () => ({
	detectCapabilities: vi.fn(async () => ({
		videoCodecs: [],
		audioCodecs: ["mp3", "flac"],
		containers: [],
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

const TRACKS: MusicTrack[] = [1, 2, 3].map((id) => ({
	id,
	title: `Song ${id}`,
	artist: "Band",
	album: "Record",
	artworkUrl: null,
	duration: 200,
}));

function sessionFor(mediaId: number): PlaybackSession {
	return {
		playSessionId: `s${mediaId}`,
		method: "direct",
		reasons: [],
		streamType: "file",
		streamUrl: `/stream/s${mediaId}/file?t=tok`,
		duration: 200,
		startPosition: 0,
		media: {
			mediaType: "track",
			mediaId,
			title: `Song ${mediaId}`,
			subtitle: "Band",
			posterUrl: null,
			backdropUrl: null,
		},
		video: null,
		audioTracks: [],
		subtitleTracks: [],
		chapters: [],
		selectedAudioIndex: null,
		selectedSubtitleIndex: null,
		next: null,
	};
}

function QueueStarter() {
	const player = useMusicPlayer();
	return (
		<button onClick={() => player.playQueue(TRACKS, 0)}>start queue</button>
	);
}

function renderPlayer() {
	const utils = render(
		<MusicPlayerProvider>
			<QueueStarter />
			<MusicPlayerBar />
		</MusicPlayerProvider>,
	);
	const audio = utils.container.querySelector("audio") as HTMLAudioElement;
	return { ...utils, audio };
}

const lastRequestedTrack = () =>
	createSession.mock.calls[createSession.mock.calls.length - 1][0].mediaId;

const setActionHandler = vi.fn();

beforeAll(() => {
	stubMediaElements();
});

beforeEach(() => {
	createSession.mockReset();
	createSession.mockImplementation(async (request) =>
		sessionFor(request.mediaId),
	);
	setActionHandler.mockClear();
	Object.defineProperty(navigator, "mediaSession", {
		configurable: true,
		value: {
			metadata: null,
			playbackState: "none",
			setActionHandler,
			setPositionState: vi.fn(),
		},
	});
	vi.stubGlobal(
		"MediaMetadata",
		class {
			constructor(public init: MediaMetadataInit) {}
		},
	);
});

afterEach(() => {
	vi.unstubAllGlobals();
});

describe("music queue", () => {
	test("plays the queue through track sessions and moves with next and previous", async () => {
		const { audio } = renderPlayer();
		expect(
			screen.queryByRole("region", { name: "Music player" }),
		).toBeNull();

		fireEvent.click(screen.getByText("start queue"));
		expect(await screen.findByText("Song 1")).toBeTruthy();
		await waitFor(() => expect(lastRequestedTrack()).toBe(1));
		expect(createSession.mock.calls[0][0].mediaType).toBe("track");
		expect(screen.getByText("1 / 3")).toBeTruthy();

		fireEvent.click(screen.getByRole("button", { name: "Next track" }));
		await waitFor(() => expect(lastRequestedTrack()).toBe(2));
		expect(screen.getByText("Song 2")).toBeTruthy();
		expect(screen.getByText("2 / 3")).toBeTruthy();

		// Early in a track, previous goes back to the track before.
		audio.currentTime = 1;
		fireEvent.click(screen.getByRole("button", { name: "Previous track" }));
		await waitFor(() => expect(lastRequestedTrack()).toBe(1));

		// Later in a track, previous restarts it.
		const callsBefore = createSession.mock.calls.length;
		audio.currentTime = 30;
		fireEvent.click(screen.getByRole("button", { name: "Previous track" }));
		expect(audio.currentTime).toBe(0);
		expect(createSession.mock.calls.length).toBe(callsBefore);
	});

	test("advances when a track ends and stops after the last one", async () => {
		const { audio } = renderPlayer();
		fireEvent.click(screen.getByText("start queue"));
		await waitFor(() => expect(lastRequestedTrack()).toBe(1));

		act(() => {
			audio.dispatchEvent(new Event("ended"));
		});
		await waitFor(() => expect(lastRequestedTrack()).toBe(2));
		act(() => {
			audio.dispatchEvent(new Event("ended"));
		});
		await waitFor(() => expect(lastRequestedTrack()).toBe(3));
		expect(
			(
				screen.getByRole("button", {
					name: "Next track",
				}) as HTMLButtonElement
			).disabled,
		).toBe(true);
		act(() => {
			audio.dispatchEvent(new Event("ended"));
		});
		expect(createSession).toHaveBeenCalledTimes(3);
	});

	test("a sleep timer that ends with the track keeps the next track from starting", async () => {
		function SleepStarter() {
			const options = useMusicOptions();
			return (
				<button onClick={options.chooseSleepAtTrackEnd}>
					sleep at the end
				</button>
			);
		}
		const { container } = render(
			<MusicPlayerProvider>
				<QueueStarter />
				<SleepStarter />
				<MusicPlayerBar />
			</MusicPlayerProvider>,
		);
		const audio = container.querySelector("audio") as HTMLAudioElement;
		fireEvent.click(screen.getByText("start queue"));
		await waitFor(() => expect(lastRequestedTrack()).toBe(1));
		await waitFor(() => expect(audio.paused).toBe(false));
		fireEvent.click(screen.getByText("sleep at the end"));

		// The position reaches the end first, which runs the timer out. The ended event follows.
		act(() => {
			audio.currentTime = 200;
			audio.dispatchEvent(new Event("timeupdate"));
		});
		act(() => {
			audio.dispatchEvent(new Event("ended"));
		});
		await act(async () => {
			await Promise.resolve();
		});
		expect(createSession).toHaveBeenCalledTimes(1);
		expect(audio.paused).toBe(true);

		// Playing again goes on as usual, and the next end starts the next track.
		fireEvent.click(screen.getByRole("button", { name: "Play" }));
		act(() => {
			audio.dispatchEvent(new Event("ended"));
		});
		await waitFor(() => expect(lastRequestedTrack()).toBe(2));
	});

	test("a track queued twice in a row plays again through a new session", async () => {
		function RepeatStarter() {
			const player = useMusicPlayer();
			return (
				<button
					onClick={() => player.playQueue([TRACKS[0], TRACKS[0]], 0)}
				>
					start repeat
				</button>
			);
		}
		const { container } = render(
			<MusicPlayerProvider>
				<RepeatStarter />
				<MusicPlayerBar />
			</MusicPlayerProvider>,
		);
		const audio = container.querySelector("audio") as HTMLAudioElement;
		fireEvent.click(screen.getByText("start repeat"));
		await waitFor(() => expect(createSession).toHaveBeenCalledTimes(1));
		act(() => {
			audio.dispatchEvent(new Event("ended"));
		});
		await waitFor(() => expect(createSession).toHaveBeenCalledTimes(2));
		expect(lastRequestedTrack()).toBe(1);
		expect(screen.getByText("2 / 2")).toBeTruthy();
	});

	test("publishes Media Session metadata and actions", async () => {
		renderPlayer();
		fireEvent.click(screen.getByText("start queue"));
		await screen.findByText("Song 1");
		const metadata = navigator.mediaSession.metadata as unknown as {
			init: MediaMetadataInit;
		};
		expect(metadata.init).toMatchObject({
			title: "Song 1",
			artist: "Band",
			album: "Record",
		});
		const actions = setActionHandler.mock.calls.map(([action]) => action);
		expect(actions).toEqual(
			expect.arrayContaining([
				"play",
				"pause",
				"nexttrack",
				"previoustrack",
				"seekto",
			]),
		);
	});

	test("closing clears the queue and hides the bar", async () => {
		renderPlayer();
		fireEvent.click(screen.getByText("start queue"));
		await screen.findByText("Song 1");
		fireEvent.click(screen.getByRole("button", { name: "Close player" }));
		expect(
			screen.queryByRole("region", { name: "Music player" }),
		).toBeNull();
	});
});

describe("music progress context", () => {
	test("position updates reach progress readers and leave player readers alone", async () => {
		// Effects without dependencies run once per committed render of their component.
		const renders = { player: 0, progress: 0 };
		// memo keeps parent renders out of the counts, so only context changes count.
		const PlayerReader = memo(function PlayerReader() {
			useMusicPlayer();
			useEffect(() => {
				renders.player += 1;
			});
			return null;
		});
		const ProgressReader = memo(function ProgressReader() {
			const { position } = useMusicProgress();
			useEffect(() => {
				renders.progress += 1;
			});
			return <span data-testid="position">{position}</span>;
		});
		const utils = render(
			<MusicPlayerProvider>
				<QueueStarter />
				<PlayerReader />
				<ProgressReader />
			</MusicPlayerProvider>,
		);
		const audio = utils.container.querySelector(
			"audio",
		) as HTMLAudioElement;
		fireEvent.click(screen.getByText("start queue"));
		await waitFor(() => expect(audio.paused).toBe(false));
		const playerBefore = renders.player;
		const progressBefore = renders.progress;
		for (const time of [1, 2, 3, 4]) {
			act(() => {
				audio.currentTime = time;
				audio.dispatchEvent(new Event("timeupdate"));
			});
		}
		expect(screen.getByTestId("position").textContent).toBe("4");
		expect(renders.progress - progressBefore).toBe(4);
		expect(renders.player).toBe(playerBefore);
	});
});

describe("stopping the music session", () => {
	function SessionStopper() {
		const player = useMusicPlayer();
		return <button onClick={player.stopSession}>stop session</button>;
	}

	test("ends the session with the final position, keeps the queue and resumes only on play", async () => {
		const utils = render(
			<MusicPlayerProvider>
				<QueueStarter />
				<SessionStopper />
				<MusicPlayerBar />
			</MusicPlayerProvider>,
		);
		const audio = utils.container.querySelector(
			"audio",
		) as HTMLAudioElement;
		fireEvent.click(screen.getByText("start queue"));
		await waitFor(() => expect(audio.paused).toBe(false));
		stopSession.mockClear();
		audio.currentTime = 42;

		fireEvent.click(screen.getByText("stop session"));
		expect(audio.paused).toBe(true);
		await waitFor(() => expect(stopSession).toHaveBeenCalledWith("s1", 42));
		// The bar stays and nothing starts again on its own.
		expect(screen.getByText("Song 1")).toBeTruthy();
		expect(createSession).toHaveBeenCalledTimes(1);

		fireEvent.click(screen.getByRole("button", { name: "Play" }));
		await waitFor(() => expect(createSession).toHaveBeenCalledTimes(2));
		expect(lastRequestedTrack()).toBe(1);
		await waitFor(() => expect(audio.paused).toBe(false));
	});
});
