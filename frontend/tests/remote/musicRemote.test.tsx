import {
	act,
	fireEvent,
	render,
	screen,
	waitFor,
} from "@testing-library/react";
import { beforeAll, beforeEach, describe, expect, test, vi } from "vitest";
import MusicPlayerBar from "@/components/player/MusicPlayerBar";
import {
	MusicPlayerProvider,
	useMusicPlayer,
} from "@/components/player/MusicPlayerContext";
import { getLibraryTrack, musicTrackFromLibrary } from "@/lib/api/music";
import {
	createPlaybackSession,
	type PlaybackSession,
} from "@/lib/api/playback";
import { listRemoteDevices, sendRemoteCommand } from "@/lib/remote/api";
import type { RemoteState } from "@/lib/remote/types";
import { stubMediaElements } from "../playback/mediaElementStub";
import {
	OWN_DEVICE_ID,
	PresenceWrapper,
	acceptHello,
	makeDevice,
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
vi.mock("@/lib/api/music", async (importOriginal) => {
	const actual = await importOriginal<typeof import("@/lib/api/music")>();
	return { ...actual, getLibraryTrack: vi.fn() };
});
vi.mock("@/lib/remote/api", async (importOriginal) => {
	const actual = await importOriginal<typeof import("@/lib/remote/api")>();
	return {
		...actual,
		listRemoteDevices: vi.fn(),
		sendRemoteCommand: vi.fn(() => Promise.resolve()),
	};
});
vi.mock("@/lib/remote/castSdk", async (importOriginal) => {
	const actual =
		await importOriginal<typeof import("@/lib/remote/castSdk")>();
	return { ...actual, loadCastSdk: vi.fn(() => Promise.resolve(false)) };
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
const libraryTrack = vi.mocked(getLibraryTrack);
const listDevices = vi.mocked(listRemoteDevices);
const sendRemote = vi.mocked(sendRemoteCommand);

function trackSession(mediaId: number): PlaybackSession {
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
		<button
			onClick={() =>
				player.playQueue([{ id: 1, title: "Song 1", artist: "Band" }])
			}
		>
			start queue
		</button>
	);
}

function renderMusic() {
	const { presence, transport } = makePresence();
	const utils = render(
		<PresenceWrapper presence={presence}>
			<MusicPlayerProvider>
				<QueueStarter />
				<MusicPlayerBar />
			</MusicPlayerProvider>
		</PresenceWrapper>,
	);
	const audio = utils.container.querySelector("audio") as HTMLAudioElement;
	return { transport, audio };
}

function lastState(transport: FakeTransport): RemoteState {
	return transport.ofType("device_state").at(-1)?.state as RemoteState;
}

async function startQueue(transport: FakeTransport, audio: HTMLAudioElement) {
	fireEvent.click(screen.getByText("start queue"));
	acceptHello(transport);
	await waitFor(() => expect(audio.paused).toBe(false));
}

beforeAll(() => {
	stubMediaElements();
});

beforeEach(() => {
	createSession.mockReset();
	createSession.mockImplementation(async (request) =>
		trackSession(request.mediaId),
	);
	libraryTrack.mockReset();
	listDevices.mockReset();
	sendRemote.mockReset();
	sendRemote.mockResolvedValue(undefined);
});

describe("music and play on another device", () => {
	test("a track loaded from another device shows its library details", async () => {
		libraryTrack.mockResolvedValue({
			id: 9,
			title: "Real Song",
			artist_name: "Real Artist",
			album_title: "Real Album",
			album_cover: "/cover-small.jpg",
			album_cover_xl: "/cover-xl.jpg",
			duration: 240,
		});
		const { transport, audio } = renderMusic();
		await startQueue(transport, audio);

		act(() =>
			sendCommand(transport, {
				command: "load",
				mediaType: "track",
				mediaId: 9,
			}),
		);
		expect(libraryTrack).toHaveBeenCalledWith(9);
		expect(await screen.findByText("Real Song")).toBeTruthy();
		expect(screen.getByText("Real Artist")).toBeTruthy();
		expect(screen.queryByText("Sent from another device")).toBeNull();
		await waitFor(() =>
			expect(createSession).toHaveBeenLastCalledWith(
				expect.objectContaining({ mediaType: "track", mediaId: 9 }),
			),
		);
		await waitFor(() =>
			expect(lastState(transport)).toMatchObject({
				mediaId: 9,
				title: "Real Song",
				subtitle: "Real Artist",
				imageUrl: "/cover-xl.jpg",
			}),
		);
	});

	test("a track whose details cannot be read still plays", async () => {
		libraryTrack.mockRejectedValue(new Error("offline"));
		const { transport, audio } = renderMusic();
		await startQueue(transport, audio);

		act(() =>
			sendCommand(transport, {
				command: "load",
				mediaType: "track",
				mediaId: 9,
			}),
		);
		expect(
			await screen.findByText("Sent from another device"),
		).toBeTruthy();
		await waitFor(() =>
			expect(createSession).toHaveBeenLastCalledWith(
				expect.objectContaining({ mediaId: 9 }),
			),
		);
	});

	test("the later of two loads wins", async () => {
		let resolveFirst: (value: {
			id: number;
			title: string;
		}) => void = () => {};
		libraryTrack
			.mockImplementationOnce(
				() =>
					new Promise((resolve) => {
						resolveFirst = resolve;
					}),
			)
			.mockResolvedValueOnce({ id: 11, title: "Second" });
		const { transport, audio } = renderMusic();
		await startQueue(transport, audio);

		act(() =>
			sendCommand(transport, {
				command: "load",
				mediaType: "track",
				mediaId: 10,
			}),
		);
		act(() =>
			sendCommand(transport, {
				command: "load",
				mediaType: "track",
				mediaId: 11,
			}),
		);
		expect(await screen.findByText("Second")).toBeTruthy();
		await act(async () => resolveFirst({ id: 10, title: "First" }));
		expect(screen.queryByText("First")).toBeNull();
		expect(screen.getByText("Second")).toBeTruthy();
	});

	test("the music bar hands the playing track to another device", async () => {
		listDevices.mockResolvedValue([makeDevice()]);
		const { transport, audio } = renderMusic();
		await startQueue(transport, audio);

		fireEvent.click(
			screen.getByRole("button", { name: "Play on another device" }),
		);
		fireEvent.click(await screen.findByText("Living room TV"));
		await waitFor(() =>
			expect(sendRemote).toHaveBeenCalledWith("tv-device-0001", {
				command: "load",
				mediaType: "track",
				mediaId: 1,
				position: 0,
				fromDeviceId: OWN_DEVICE_ID,
			}),
		);
		await waitFor(() => expect(audio.paused).toBe(true));
		expect(
			await screen.findByRole("dialog", {
				name: "Remote control for Living room TV",
			}),
		).toBeTruthy();
	});
});

describe("library track details", () => {
	test("uses the largest album cover and fills missing fields", () => {
		expect(
			musicTrackFromLibrary({
				id: 3,
				title: "Song",
				album_cover_medium: "/medium.jpg",
				album_cover_big: "/big.jpg",
			}),
		).toEqual({
			id: 3,
			title: "Song",
			artist: null,
			album: null,
			artworkUrl: "/big.jpg",
			duration: null,
		});
	});
});
