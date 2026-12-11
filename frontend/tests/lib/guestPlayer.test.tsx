import {
	act,
	fireEvent,
	render,
	screen,
	waitFor,
} from "@testing-library/react";
import { beforeAll, beforeEach, describe, expect, test, vi } from "vitest";
import type {
	PlaybackSession,
	PlaybackSubtitleTrack,
} from "@/lib/api/playback";
import type { PartySnapshot } from "@/lib/party/api";
import type { RealtimeMessage } from "@/lib/realtime";
import { stubMediaElements } from "../playback/mediaElementStub";

const socket = vi.hoisted(() => ({
	handlers: new Set<(message: RealtimeMessage) => void>(),
}));
vi.mock("@/lib/realtime", () => ({
	RealtimeClient: class {
		connect() {}
		close() {}
		send() {
			return true;
		}
		subscribe(handler: (message: RealtimeMessage) => void) {
			socket.handlers.add(handler);
			return () => socket.handlers.delete(handler);
		}
		onOpen() {
			return () => {};
		}
		isOpen() {
			return false;
		}
	},
}));
vi.mock("@/lib/party/api", async (importOriginal) => {
	const actual = await importOriginal<typeof import("@/lib/party/api")>();
	return {
		...actual,
		createGuestSession: vi.fn(),
		reportGuestProgress: vi.fn(async () => null),
		stopGuestSession: vi.fn(),
		guestSocketBase: () => "ws://kinora.test/api/v1/parties/guest",
	};
});
vi.mock("@/lib/api/subtitles", async (importOriginal) => {
	const actual = await importOriginal<typeof import("@/lib/api/subtitles")>();
	return { ...actual, saveSubtitleOffset: vi.fn() };
});
vi.mock("@/lib/playback/subtitles/renderers", () => ({
	createAssRenderer: vi.fn(),
	createPgsRenderer: vi.fn(),
}));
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

import GuestPlayer from "@/components/party/GuestPlayer";
import { createGuestSession, stopGuestSession } from "@/lib/party/api";
import { saveSubtitleOffset } from "@/lib/api/subtitles";
import {
	createAssRenderer,
	createPgsRenderer,
} from "@/lib/playback/subtitles/renderers";

const createSession = vi.mocked(createGuestSession);
const assRenderer = vi.mocked(createAssRenderer);
const pgsRenderer = vi.mocked(createPgsRenderer);

function track(
	overrides: Partial<PlaybackSubtitleTrack>,
): PlaybackSubtitleTrack {
	return {
		index: 3,
		language: "eng",
		title: null,
		codec: "subrip",
		forced: false,
		default: false,
		external: false,
		url: null,
		format: "text",
		...overrides,
	};
}

function session(id: string, mediaTitle: string): PlaybackSession {
	return {
		playSessionId: id,
		method: "direct",
		reasons: [],
		streamType: "file",
		streamUrl: `/stream/${id}/file?t=tok`,
		duration: 600,
		startPosition: 0,
		media: {
			mediaType: "episode",
			mediaId: 0,
			title: mediaTitle,
			subtitle: null,
			posterUrl: null,
			backdropUrl: null,
		},
		video: { codec: "h264", width: 1280, height: 720, hdrType: null },
		audioTracks: [],
		subtitleTracks: [
			track({ index: 3, url: `/stream/${id}/subs/3.vtt?t=tok` }),
			track({
				index: 5,
				language: "jpn",
				codec: "ass",
				format: "ass",
				url: `/stream/${id}/subs/5.vtt?t=tok`,
				assUrl: `/stream/${id}/subs/5.ass?t=tok`,
			}),
			track({
				index: 6,
				language: "fre",
				codec: "hdmv_pgs_subtitle",
				format: "pgs",
				supUrl: `/stream/${id}/subs/6.sup?t=tok`,
			}),
		],
		chapters: [],
		selectedAudioIndex: null,
		selectedSubtitleIndex: null,
		next: null,
		fontsUrl: `/stream/${id}/fonts?t=tok`,
		fonts: [
			{
				name: "Body.ttf",
				mimetype: "font/ttf",
				url: "/stream/fonts/1/0?v=a&t=f",
			},
		],
		subtitleStyle: {
			size: "medium",
			color: "#ffffff",
			background: "shadow",
			position: "bottom",
		},
	};
}

const SNAPSHOT = {
	party: {
		id: 7,
		title: "Show S1E1",
		mediaType: "episode",
		hostName: "ana",
		guestControl: false,
		quality: null,
		active: true,
	},
	me: {
		memberId: 9,
		kind: "guest",
		name: "Sam",
		canControl: false,
		isHost: false,
	},
	state: { paused: true, position: 12, rate: 1, at: 0, seq: 1, by: 1 },
	serverTime: 0,
	members: [],
	chat: [],
} as unknown as PartySnapshot;

function pick(label: string, option: string) {
	fireEvent.click(screen.getByRole("button", { name: label }));
	fireEvent.click(screen.getByRole("option", { name: option }));
}

beforeAll(() => stubMediaElements());

beforeEach(() => {
	vi.clearAllMocks();
	socket.handlers.clear();
	const renderer = { setOffset: vi.fn(), destroy: vi.fn() };
	assRenderer.mockResolvedValue(renderer);
	pgsRenderer.mockResolvedValue(renderer);
	createSession.mockResolvedValueOnce(session("s1", "First"));
	createSession.mockResolvedValueOnce(session("s2", "Second"));
});

describe("the guest player", () => {
	test("draws ASS with the file's fonts and PGS, with a delay kept in the player", async () => {
		render(
			<GuestPlayer
				snapshot={SNAPSHOT}
				guestToken="g"
				onLeave={() => {}}
			/>,
		);
		await waitFor(() => expect(createSession).toHaveBeenCalledTimes(1));
		await screen.findByRole("button", { name: "Subtitles" });

		pick("Subtitles", "Japanese");
		await waitFor(() => expect(assRenderer).toHaveBeenCalled());
		const options = assRenderer.mock.calls[0][0];
		expect(options.url).toBe("/stream/s1/subs/5.ass?t=tok");
		expect(options.fontsUrl).toBe("/stream/s1/fonts?t=tok");
		expect(options.fonts?.[0].name).toBe("Body.ttf");
		expect(
			screen
				.getByTestId("subtitle-overlay")
				.querySelector('canvas[data-subtitle-renderer="ass"]'),
		).toBeTruthy();

		fireEvent.click(screen.getByLabelText("Show subtitles later"));
		fireEvent.click(screen.getByLabelText("Show subtitles later"));
		expect(screen.getByLabelText("Subtitle delay").textContent).toBe(
			"+0.20 s",
		);
		const renderer = await assRenderer.mock.results[0].value;
		await waitFor(() =>
			expect(renderer.setOffset).toHaveBeenLastCalledWith(0.2),
		);
		expect(saveSubtitleOffset).not.toHaveBeenCalled();

		pick("Subtitles", "French");
		await waitFor(() => expect(pgsRenderer).toHaveBeenCalled());
		expect(pgsRenderer.mock.calls[0][0].url).toBe(
			"/stream/s1/subs/6.sup?t=tok",
		);
	});

	test("follows the party to its next item with a new session", async () => {
		render(
			<GuestPlayer
				snapshot={SNAPSHOT}
				guestToken="g"
				onLeave={() => {}}
			/>,
		);
		await waitFor(() => expect(createSession).toHaveBeenCalledTimes(1));
		await screen.findByRole("button", { name: "Subtitles" });
		pick("Subtitles", "Japanese");
		act(() =>
			socket.handlers.forEach((handler) =>
				handler({
					type: "party_moved",
					partyId: 7,
					party: { id: 7, mediaType: "episode", title: "Show S1E2" },
					state: {
						paused: true,
						position: 0,
						rate: 1,
						at: 0,
						seq: 2,
						by: null,
					},
					serverTime: 0,
				} as unknown as RealtimeMessage),
			),
		);
		await waitFor(() => expect(createSession).toHaveBeenCalledTimes(2));
		expect(createSession.mock.calls[1][1].startPosition).toBe(0);
		expect(screen.getByRole("heading", { name: "Show S1E2" })).toBeTruthy();
		expect(screen.queryByLabelText("Show subtitles later")).toBeNull();
	});

	test("stops a session that opens after the guest left the player", async () => {
		let finish: (value: PlaybackSession) => void = () => {};
		createSession.mockReset();
		createSession.mockReturnValueOnce(
			new Promise<PlaybackSession>((resolve) => {
				finish = resolve;
			}),
		);
		const { unmount } = render(
			<GuestPlayer
				snapshot={SNAPSHOT}
				guestToken="g"
				onLeave={() => {}}
			/>,
		);
		await waitFor(() => expect(createSession).toHaveBeenCalledTimes(1));
		unmount();
		await act(async () => finish(session("s9", "Late")));
		expect(vi.mocked(stopGuestSession)).toHaveBeenCalledWith(
			"s9",
			"tok",
			0,
		);
	});

	test("plays at most the party's quality and follows the host's changes", async () => {
		render(
			<GuestPlayer
				snapshot={
					{
						...SNAPSHOT,
						party: { ...SNAPSHOT.party, quality: "720" },
					} as PartySnapshot
				}
				guestToken="g"
				onLeave={() => {}}
			/>,
		);
		await waitFor(() => expect(createSession).toHaveBeenCalledTimes(1));
		expect(createSession.mock.calls[0][1].maxHeight).toBe(720);
		fireEvent.click(await screen.findByRole("button", { name: "Quality" }));
		// The 720p source fits the party's quality, so the original is offered.
		expect(
			screen.getAllByRole("option").map((option) => option.textContent),
		).toEqual(["Original", "480p"]);
		fireEvent.keyDown(document, { key: "Escape" });
		act(() =>
			socket.handlers.forEach((handler) =>
				handler({
					type: "party_updated",
					partyId: 7,
					party: { ...SNAPSHOT.party, quality: "480" },
				} as unknown as RealtimeMessage),
			),
		);
		await waitFor(() => expect(createSession).toHaveBeenCalledTimes(2));
		expect(createSession.mock.calls[1][1].maxHeight).toBe(480);
	});
});
