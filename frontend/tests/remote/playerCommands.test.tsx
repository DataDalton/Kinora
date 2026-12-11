import {
	act,
	fireEvent,
	render,
	screen,
	waitFor,
} from "@testing-library/react";
import { beforeAll, beforeEach, describe, expect, test, vi } from "vitest";
import VideoPlayer from "@/components/player/VideoPlayer";
import {
	MusicPlayerProvider,
	useMusicPlayer,
} from "@/components/player/MusicPlayerContext";
import {
	createPlaybackSession,
	type PlaybackSession,
} from "@/lib/api/playback";
import { volumeStore } from "@/lib/playback/volumeStore";
import type { RemoteState } from "@/lib/remote/types";
import { stubMediaElements } from "../playback/mediaElementStub";
import {
	PresenceWrapper,
	acceptHello,
	makePresence,
	sendCommand,
	type FakeTransport,
} from "./remoteSupport";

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

function movieSession(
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
			mediaId: 7,
			title: "Pilot",
			subtitle: "Season 1",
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
		subtitleTracks: [],
		chapters: [],
		selectedAudioIndex: 1,
		selectedSubtitleIndex: null,
		next: { mediaType: "episode", mediaId: 8, title: "Episode 2" },
		...overrides,
	};
}

function lastState(transport: FakeTransport): RemoteState {
	return transport.ofType("device_state").at(-1)?.state as RemoteState;
}

async function renderVideo() {
	const { presence, transport } = makePresence();
	const navigate = vi.fn();
	const onExit = vi.fn();
	const onNext = vi.fn();
	const utils = render(
		<PresenceWrapper presence={presence} navigate={navigate}>
			<VideoPlayer
				mediaType="episode"
				mediaId={7}
				onExit={onExit}
				onNext={onNext}
			/>
		</PresenceWrapper>,
	);
	await screen.findByText("Pilot");
	const video = utils.container.querySelector("video") as HTMLVideoElement;
	acceptHello(transport);
	return {
		transport,
		navigate,
		onExit,
		onNext,
		video,
		unmount: utils.unmount,
	};
}

beforeAll(() => {
	stubMediaElements();
});

beforeEach(() => {
	createSession.mockReset();
	localStorage.clear();
	volumeStore.set({ volume: 1, muted: false });
});

describe("video player commands", () => {
	test("registers as a device and reports what it plays", async () => {
		createSession.mockResolvedValueOnce(movieSession());
		const { transport } = await renderVideo();
		expect(transport.ofType("device_hello")).toHaveLength(1);
		const state = lastState(transport);
		expect(state).toMatchObject({
			playing: true,
			mediaType: "episode",
			mediaId: 7,
			title: "Pilot",
			paused: true,
			audioIndex: 1,
			next: { mediaId: 8 },
		});
		expect(state.audioTracks.map((track) => track.index)).toEqual([1, 2]);
	});

	test("play, pause, seek and volume act on the video", async () => {
		createSession.mockResolvedValueOnce(movieSession());
		const { transport, video } = await renderVideo();
		act(() => sendCommand(transport, { command: "play" }));
		expect(video.paused).toBe(false);
		act(() => sendCommand(transport, { command: "pause" }));
		expect(video.paused).toBe(true);
		act(() => sendCommand(transport, { command: "seek", position: 120 }));
		expect(video.currentTime).toBe(120);
		act(() => sendCommand(transport, { command: "volume", volume: 0.25 }));
		expect(volumeStore.getSnapshot()).toEqual({
			volume: 0.25,
			muted: false,
		});
		act(() => sendCommand(transport, { command: "volume", muted: true }));
		expect(volumeStore.getSnapshot()).toEqual({
			volume: 0.25,
			muted: true,
		});
	});

	test("next, stop and an audio change use the player's own paths", async () => {
		createSession.mockResolvedValueOnce(movieSession());
		const { transport, onNext, onExit } = await renderVideo();
		act(() => sendCommand(transport, { command: "next" }));
		expect(onNext).toHaveBeenCalledWith({
			mediaType: "episode",
			mediaId: 8,
			title: "Episode 2",
		});

		createSession.mockResolvedValueOnce(
			movieSession({ playSessionId: "second", selectedAudioIndex: 2 }),
		);
		act(() => sendCommand(transport, { command: "audio", index: 2 }));
		await waitFor(() => expect(createSession).toHaveBeenCalledTimes(2));
		expect(createSession.mock.calls[1][0]).toMatchObject({
			audioStreamIndex: 2,
		});

		act(() => sendCommand(transport, { command: "stop" }));
		expect(onExit).toHaveBeenCalledTimes(1);
	});

	test("load opens another item and seeks within the same one", async () => {
		createSession.mockResolvedValueOnce(movieSession());
		const { transport, navigate, video } = await renderVideo();
		act(() =>
			sendCommand(transport, {
				command: "load",
				mediaType: "movie",
				mediaId: 3,
				position: 30,
			}),
		);
		expect(navigate).toHaveBeenCalledWith("/play/movie/3?t=30");

		act(() =>
			sendCommand(transport, {
				command: "load",
				mediaType: "episode",
				mediaId: 7,
				position: 45,
			}),
		);
		expect(video.currentTime).toBe(45);
		expect(video.paused).toBe(false);
		expect(navigate).toHaveBeenCalledTimes(1);
	});

	test("unmounting the player says goodbye", async () => {
		createSession.mockResolvedValueOnce(movieSession());
		const { transport, unmount } = await renderVideo();
		expect(transport.ofType("device_goodbye")).toHaveLength(0);
		unmount();
		expect(transport.ofType("device_goodbye")).toHaveLength(1);
	});

	test("the player looks and works the same with nothing to cast to", async () => {
		createSession.mockResolvedValueOnce(movieSession());
		const utils = render(
			<VideoPlayer
				mediaType="episode"
				mediaId={7}
				onExit={vi.fn()}
				onNext={vi.fn()}
			/>,
		);
		await screen.findByText("Pilot");
		const video = utils.container.querySelector(
			"video",
		) as HTMLVideoElement;
		fireEvent.click(screen.getByRole("button", { name: "Play" }));
		expect(video.paused).toBe(false);
		fireEvent.click(
			screen.getByRole("button", { name: "Watch elsewhere" }),
		);
		expect(
			await screen.findByRole("menuitem", {
				name: /Play on another device/,
			}),
		).toBeTruthy();
	});
});

function QueueStarter() {
	const player = useMusicPlayer();
	return (
		<button
			onClick={() =>
				player.playQueue([
					{ id: 1, title: "Song 1", artist: "Band" },
					{ id: 2, title: "Song 2", artist: "Band" },
				])
			}
		>
			start queue
		</button>
	);
}

describe("music player commands", () => {
	beforeEach(() => {
		createSession.mockImplementation(async (request) =>
			movieSession({
				playSessionId: `s${request.mediaId}`,
				media: {
					mediaType: "track",
					mediaId: request.mediaId,
					title: `Song ${request.mediaId}`,
					subtitle: "Band",
					posterUrl: null,
					backdropUrl: null,
				},
				video: null,
				next: null,
			}),
		);
	});

	test("registers while a track is loaded and follows commands", async () => {
		const { presence, transport } = makePresence();
		const utils = render(
			<PresenceWrapper presence={presence}>
				<MusicPlayerProvider>
					<QueueStarter />
				</MusicPlayerProvider>
			</PresenceWrapper>,
		);
		expect(transport.ofType("device_hello")).toHaveLength(0);
		fireEvent.click(screen.getByText("start queue"));
		expect(transport.ofType("device_hello")).toHaveLength(1);
		acceptHello(transport);
		const audio = utils.container.querySelector(
			"audio",
		) as HTMLAudioElement;
		await waitFor(() => expect(audio.paused).toBe(false));
		expect(lastState(transport)).toMatchObject({
			mediaType: "track",
			mediaId: 1,
			title: "Song 1",
			next: { mediaId: 2, title: "Song 2" },
		});

		act(() => sendCommand(transport, { command: "pause" }));
		expect(audio.paused).toBe(true);
		act(() => sendCommand(transport, { command: "seek", position: 50 }));
		expect(audio.currentTime).toBe(50);
		act(() => sendCommand(transport, { command: "next" }));
		await waitFor(() =>
			expect(createSession).toHaveBeenLastCalledWith(
				expect.objectContaining({ mediaId: 2 }),
			),
		);

		act(() => sendCommand(transport, { command: "stop" }));
		await waitFor(() =>
			expect(transport.ofType("device_goodbye")).toHaveLength(1),
		);
	});
});
