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
	createPlaybackSession,
	type PlaybackSession,
} from "@/lib/api/playback";
import type { PartyQuality, PartySnapshot } from "@/lib/party/api";
import { PartyRoom, type PartyTransport } from "@/lib/party/room";
import type { RealtimeMessage } from "@/lib/realtime";
import { stubMediaElements } from "./mediaElementStub";

vi.mock("@/lib/api/playback", async (importOriginal) => {
	const actual = await importOriginal<typeof import("@/lib/api/playback")>();
	return {
		...actual,
		createPlaybackSession: vi.fn(),
		stopPlaybackSession: vi.fn(() => Promise.resolve()),
		reportProgress: vi.fn(() => Promise.resolve()),
		checkPlaybackSession: vi.fn(),
	};
});
vi.mock("@/lib/party/api", async (importOriginal) => {
	const actual = await importOriginal<typeof import("@/lib/party/api")>();
	return {
		...actual,
		updateParty: vi.fn(async () => ({})),
		storedReactions: vi.fn(async () => ({ reactions: [], canHost: false })),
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
		maxHeight: 2160,
		maxAudioChannels: 2,
	})),
}));
vi.mock("@/lib/playback/attachStream", () => ({
	attachStream: vi.fn(async () => () => {}),
	preloadHls: vi.fn(),
}));

import { updateParty } from "@/lib/party/api";

const createSession = vi.mocked(createPlaybackSession);
const patchParty = vi.mocked(updateParty);

function makeSession(id: string): PlaybackSession {
	return {
		playSessionId: id,
		method: "direct",
		reasons: [],
		streamType: "file",
		streamUrl: `/stream/${id}/file?t=tok`,
		duration: 3600,
		startPosition: 0,
		media: {
			mediaType: "movie",
			mediaId: 3,
			title: "Heat",
			subtitle: null,
			posterUrl: null,
			backdropUrl: null,
		},
		video: { codec: "h264", width: 3840, height: 2160, hdrType: "SDR" },
		audioTracks: [],
		subtitleTracks: [],
		chapters: [],
		selectedAudioIndex: null,
		selectedSubtitleIndex: null,
		next: null,
	};
}

function makeRoom(kind: "host" | "member", quality: PartyQuality | null) {
	const sent: Array<Record<string, unknown>> = [];
	const transport: PartyTransport = {
		send: (message) => {
			sent.push(message as Record<string, unknown>);
			return true;
		},
		subscribe: () => () => {},
		onOpen: () => () => {},
		isOpen: () => false,
	};
	const snapshot: PartySnapshot = {
		party: {
			id: 7,
			title: "Heat",
			mediaType: "movie",
			mediaId: 3,
			hostName: "ana",
			hostUserId: 1,
			locked: false,
			hasPin: false,
			guestControl: false,
			quality,
			createdAt: null,
			active: true,
		},
		me: {
			memberId: kind === "host" ? 1 : 2,
			kind,
			name: kind,
			canControl: true,
			isHost: kind === "host",
		},
		state: { paused: true, position: 0, rate: 1, at: 0, seq: 0, by: null },
		serverTime: 0,
		members: [],
		chat: [],
	};
	return { room: new PartyRoom(snapshot, transport), sent };
}

// The host changed the party's quality.
function hostChose(room: PartyRoom, quality: PartyQuality | null) {
	act(() =>
		room.receive({
			type: "party_updated",
			partyId: 7,
			party: { ...room.getView().party, quality },
		} as unknown as RealtimeMessage),
	);
}

function renderPlayer(room: PartyRoom) {
	const utils = render(
		<VideoPlayer
			mediaType="movie"
			mediaId={3}
			onExit={() => {}}
			onNext={() => {}}
			party={room}
		/>,
	);
	const video = utils.container.querySelector("video") as HTMLVideoElement;
	return { ...utils, video };
}

async function openQuality(): Promise<string[]> {
	fireEvent.click(screen.getByRole("button", { name: "Playback settings" }));
	// The settings panel lists Quality once the session has started, which takes longer on a
	// busy CI runner than the default wait.
	fireEvent.click(
		await screen.findByRole(
			"button",
			{ name: "Quality" },
			{ timeout: 10_000 },
		),
	);
	return screen
		.getAllByRole("option")
		.map((option) => option.textContent ?? "");
}

beforeAll(() => stubMediaElements());

beforeEach(() => {
	vi.clearAllMocks();
	localStorage.clear();
	let count = 0;
	createSession.mockImplementation(async () => makeSession(`s${++count}`));
});

describe("quality in a watch party", () => {
	test("a member starts at the party's quality and may only pick lower", async () => {
		const { room } = makeRoom("member", "1080");
		renderPlayer(room);
		await screen.findByText("Heat");
		expect(createSession.mock.calls[0][0]).toMatchObject({
			maxHeight: 1080,
		});
		const options = await openQuality();
		expect(options).toEqual(["1080p", "720p", "480p"]);
	});

	test("a member who never picked follows the host, and a pick above the cap comes down", async () => {
		const { room } = makeRoom("member", "1080");
		renderPlayer(room);
		await screen.findByText("Heat");

		hostChose(room, "720");
		await waitFor(() => expect(createSession).toHaveBeenCalledTimes(2));
		expect(createSession.mock.calls[1][0]).toMatchObject({
			maxHeight: 720,
		});

		// The member picks lower, then the host goes higher, and the member's pick stays.
		await openQuality();
		fireEvent.click(screen.getByRole("option", { name: "480p" }));
		await waitFor(() => expect(createSession).toHaveBeenCalledTimes(3));
		hostChose(room, "2160");
		hostChose(room, "1080");
		expect(createSession).toHaveBeenCalledTimes(3);

		// A host change below the member's pick brings the member down to it.
		fireEvent.click(screen.getByRole("button", { name: "Quality" }));
		fireEvent.click(screen.getByRole("option", { name: "720p" }));
		await waitFor(() => expect(createSession).toHaveBeenCalledTimes(4));
		hostChose(room, "480");
		await waitFor(() => expect(createSession).toHaveBeenCalledTimes(5));
		expect(createSession.mock.calls[4][0]).toMatchObject({
			maxHeight: 480,
		});
		expect(patchParty).not.toHaveBeenCalled();
	});

	test("the host's quality choice becomes the party's, sent only when it changes", async () => {
		const { room } = makeRoom("host", null);
		renderPlayer(room);
		await screen.findByText("Heat");
		expect(createSession.mock.calls[0][0].maxHeight).toBeUndefined();
		const options = await openQuality();
		expect(options[0]).toContain("Original");
		fireEvent.click(screen.getByRole("option", { name: "720p" }));
		await waitFor(() =>
			expect(patchParty).toHaveBeenCalledWith(7, { quality: "720" }),
		);
		hostChose(room, "720");
		patchParty.mockClear();
		fireEvent.click(screen.getByRole("button", { name: "Quality" }));
		fireEvent.click(screen.getByRole("option", { name: "720p" }));
		fireEvent.click(screen.getByRole("button", { name: "Quality" }));
		fireEvent.click(screen.getByRole("option", { name: /Original/ }));
		await waitFor(() =>
			expect(patchParty).toHaveBeenCalledWith(7, { quality: null }),
		);
		expect(patchParty).toHaveBeenCalledTimes(1);
	});
});

describe("the end of the party's item", () => {
	test("a player that may steer reports it to the party", async () => {
		const { room, sent } = makeRoom("member", null);
		const { video } = renderPlayer(room);
		await screen.findByText("Heat");
		act(() => {
			fireEvent(video, new Event("ended"));
		});
		expect(sent).toContainEqual({
			type: "party_finished",
			partyId: 7,
			mediaType: "movie",
			mediaId: 3,
		});
	});
});
