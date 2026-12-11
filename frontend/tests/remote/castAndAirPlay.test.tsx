/**
 * @vitest-environment jsdom
 * @vitest-environment-options {"url": "http://192.168.1.20:3000/play/episode/41"}
 */
import {
	act,
	fireEvent,
	render,
	screen,
	waitFor,
} from "@testing-library/react";
import { useRef } from "react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import PlayOnButton, {
	type PlayOnItem,
} from "@/components/remote/PlayOnButton";
import {
	createPlaybackSession,
	stopPlaybackSession,
	type PlaybackSession,
} from "@/lib/api/playback";
import { listRemoteDevices } from "@/lib/remote/api";
import {
	CHROMECAST_CAPABILITIES,
	castAddressNote,
	getActiveCast,
} from "@/lib/remote/cast";
import { CAST_SDK_URL, loadCastSdk, resetCastSdk } from "@/lib/remote/castSdk";

vi.mock("@/lib/api/playback", async (importOriginal) => {
	const actual = await importOriginal<typeof import("@/lib/api/playback")>();
	return {
		...actual,
		createPlaybackSession: vi.fn(),
		stopPlaybackSession: vi.fn(() => Promise.resolve()),
		reportProgress: vi.fn(() => Promise.resolve(null)),
	};
});
vi.mock("@/lib/remote/api", async (importOriginal) => {
	const actual = await importOriginal<typeof import("@/lib/remote/api")>();
	return { ...actual, listRemoteDevices: vi.fn(() => Promise.resolve([])) };
});

const createSession = vi.mocked(createPlaybackSession);
const stopSession = vi.mocked(stopPlaybackSession);
vi.mocked(listRemoteDevices);

function castSessionFor(): PlaybackSession {
	return {
		playSessionId: "cast-1",
		method: "remux",
		reasons: [],
		streamType: "hls",
		streamUrl: "/stream/cast-1/master.m3u8?t=tok",
		duration: 3000,
		startPosition: 615.4,
		media: {
			mediaType: "episode",
			mediaId: 41,
			title: "Pilot",
			subtitle: "Season 1",
			posterUrl: null,
			backdropUrl: "https://image.tmdb.org/t/p/w1280/b.jpg",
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
				url: "/stream/cast-1/subs/3.vtt?t=tok",
			},
		],
		chapters: [],
		selectedAudioIndex: 1,
		selectedSubtitleIndex: null,
		next: null,
	};
}

// A stand-in for the Cast framework and chrome.cast the SDK script defines.
function installCastSdk() {
	const editTracksInfo = vi.fn((_request: unknown, ok: () => void) => ok());
	const castSession = {
		loadMedia: vi.fn(async (_request: unknown) => undefined),
		getMediaSession: () => ({ idleReason: null, editTracksInfo }),
		getCastDevice: () => ({ friendlyName: "Bedroom TV" }),
	};
	let current: typeof castSession | null = null;
	const context = {
		setOptions: vi.fn(),
		requestSession: vi.fn(async () => {
			current = castSession;
		}),
		getCurrentSession: () => current,
		endCurrentSession: vi.fn(() => {
			current = null;
		}),
		addEventListener: vi.fn(),
		removeEventListener: vi.fn(),
	};
	const playerController = {
		playOrPause: vi.fn(),
		stop: vi.fn(),
		seek: vi.fn(),
		setVolumeLevel: vi.fn(),
		muteOrUnmute: vi.fn(),
		addEventListener: vi.fn(),
		removeEventListener: vi.fn(),
	};
	class RemotePlayer {
		isConnected = true;
		isMediaLoaded = true;
		isPaused = false;
		currentTime = 615;
		duration = 3000;
		volumeLevel = 1;
		isMuted = false;
		playerState = "PLAYING";
	}
	const scope = window as unknown as Record<string, unknown>;
	scope.cast = {
		framework: {
			CastContext: { getInstance: () => context },
			CastContextEventType: {
				SESSION_STATE_CHANGED: "sessionstatechanged",
			},
			SessionState: { SESSION_ENDED: "SESSION_ENDED" },
			RemotePlayer,
			RemotePlayerController: function RemotePlayerController() {
				return playerController;
			},
			RemotePlayerEventType: { ANY_CHANGE: "anyChanged" },
		},
	};
	scope.chrome = {
		cast: {
			AutoJoinPolicy: { ORIGIN_SCOPED: "origin_scoped" },
			Image: class {
				constructor(public url: string) {}
			},
			media: {
				DEFAULT_MEDIA_RECEIVER_APP_ID: "CC1AD845",
				MediaInfo: class {
					constructor(
						public contentId: string,
						public contentType: string,
					) {}
				},
				GenericMediaMetadata: class {},
				LoadRequest: class {
					constructor(public media: unknown) {}
				},
				Track: class {
					constructor(
						public trackId: number,
						public type: string,
					) {}
				},
				TrackType: { TEXT: "TEXT" },
				TextTrackType: { SUBTITLES: "SUBTITLES" },
				StreamType: { BUFFERED: "BUFFERED" },
				HlsSegmentFormat: { FMP4: "fmp4" },
				HlsVideoSegmentFormat: { FMP4: "fmp4" },
				EditTracksInfoRequest: class {
					constructor(public activeTrackIds: number[]) {}
				},
			},
		},
	};
	return { context, castSession, playerController, editTracksInfo };
}

const ITEM: PlayOnItem = {
	mediaType: "episode",
	mediaId: 41,
	getPosition: () => 615.4,
	audioIndex: 1,
	subtitleIndex: 3,
};

function PlayerWithButton({ onHandoff }: { onHandoff?: () => void }) {
	const videoRef = useRef<HTMLVideoElement>(null);
	return (
		<>
			<video ref={videoRef} data-testid="video" />
			<PlayOnButton
				className=""
				menuStyle={{}}
				item={ITEM}
				videoRef={videoRef}
				onHandoff={onHandoff}
			/>
		</>
	);
}

function openMenu() {
	fireEvent.click(
		screen.getByRole("button", { name: "Play on another device" }),
	);
}

beforeEach(() => {
	resetCastSdk();
	createSession.mockReset();
	stopSession.mockClear();
});

afterEach(() => {
	getActiveCast()?.retire();
	const scope = window as unknown as Record<string, unknown>;
	delete scope.cast;
	delete scope.chrome;
	delete scope.__onGCastApiAvailable;
	delete scope.WebKitPlaybackTargetAvailabilityEvent;
	delete (HTMLVideoElement.prototype as unknown as Record<string, unknown>)
		.webkitShowPlaybackTargetPicker;
	document.head
		.querySelectorAll("script")
		.forEach((script) => script.remove());
});

describe("Cast SDK loading", () => {
	test("loads Google's sender script once and selects the Default Media Receiver", async () => {
		const first = loadCastSdk();
		const second = loadCastSdk();
		const scripts = document.head.querySelectorAll("script");
		expect(scripts).toHaveLength(1);
		expect(scripts[0].getAttribute("src")).toBe(CAST_SDK_URL);
		expect(CAST_SDK_URL).toBe(
			"https://www.gstatic.com/cv/js/sender/v1/cast_sender.js?loadCastFramework=1",
		);
		const { context } = installCastSdk();
		(
			window as unknown as {
				__onGCastApiAvailable: (ok: boolean) => void;
			}
		).__onGCastApiAvailable(true);
		expect(await first).toBe(true);
		expect(await second).toBe(true);
		expect(context.setOptions).toHaveBeenCalledWith({
			receiverApplicationId: "CC1AD845",
			autoJoinPolicy: "origin_scoped",
		});
	});

	test("a browser without casting reports it unavailable", async () => {
		const loading = loadCastSdk();
		(
			window as unknown as {
				__onGCastApiAvailable: (ok: boolean) => void;
			}
		).__onGCastApiAvailable(false);
		expect(await loading).toBe(false);
	});

	test("the script is only requested once the menu opens", async () => {
		render(<PlayerWithButton />);
		expect(document.head.querySelectorAll("script")).toHaveLength(0);
		openMenu();
		expect(
			await screen.findByText("Looking for Chromecast support"),
		).toBeTruthy();
		expect(document.head.querySelectorAll("script")).toHaveLength(1);
	});
});

describe("casting to a Chromecast", () => {
	test("opens a session for the receiver and loads it on the TV", async () => {
		const sdk = installCastSdk();
		createSession.mockResolvedValueOnce(castSessionFor());
		const onHandoff = vi.fn();
		render(<PlayerWithButton onHandoff={onHandoff} />);
		openMenu();
		fireEvent.click(
			await screen.findByRole("button", { name: "Chromecast" }),
		);

		await screen.findByRole("dialog", {
			name: "Remote control for Bedroom TV",
		});
		expect(sdk.context.requestSession).toHaveBeenCalledTimes(1);
		expect(createSession).toHaveBeenCalledWith({
			mediaType: "episode",
			mediaId: 41,
			startPosition: 615.4,
			audioStreamIndex: 1,
			subtitleStreamIndex: 3,
			capabilities: CHROMECAST_CAPABILITIES,
		});
		expect(CHROMECAST_CAPABILITIES.videoCodecs).toEqual(["h264"]);
		expect(CHROMECAST_CAPABILITIES.audioCodecs).toEqual(
			expect.arrayContaining(["aac", "ac3", "eac3"]),
		);
		const request = sdk.castSession.loadMedia.mock.calls[0][0] as {
			media: Record<string, unknown>;
			currentTime: number;
			autoplay: boolean;
			activeTrackIds: number[];
		};
		expect(request.media.contentId).toBe(
			"http://192.168.1.20:3000/stream/cast-1/master.m3u8?t=tok",
		);
		expect(request.media.contentType).toBe("application/x-mpegurl");
		expect(request.media.hlsSegmentFormat).toBe("fmp4");
		expect(request.media.hlsVideoSegmentFormat).toBe("fmp4");
		expect(request.currentTime).toBe(615.4);
		expect(request.activeTrackIds).toEqual([4]);
		const [track] = request.media.tracks as Array<Record<string, unknown>>;
		expect(track.trackContentId).toBe(
			"http://192.168.1.20:3000/stream/cast-1/subs/3.vtt?t=tok",
		);
		expect(onHandoff).toHaveBeenCalledTimes(1);
		expect(screen.getByText("Casting to")).toBeTruthy();

		fireEvent.click(screen.getByRole("button", { name: "Pause" }));
		expect(sdk.playerController.playOrPause).toHaveBeenCalledTimes(1);
		fireEvent.click(
			screen.getByRole("button", { name: "Forward 10 seconds" }),
		);
		expect(sdk.playerController.seek).toHaveBeenCalledTimes(1);
		fireEvent.click(screen.getByRole("button", { name: "Subtitles" }));
		fireEvent.click(screen.getByRole("option", { name: "Off" }));
		await waitFor(() =>
			expect(sdk.editTracksInfo).toHaveBeenCalledTimes(1),
		);

		fireEvent.click(screen.getByRole("button", { name: "Stop casting" }));
		expect(sdk.context.endCurrentSession).toHaveBeenCalledWith(true);
		// The session ends at the position the forward skip moved the TV to.
		await waitFor(() =>
			expect(stopSession).toHaveBeenCalledWith(
				"cast-1",
				expect.closeTo(625, 0),
			),
		);
		expect(getActiveCast()).toBeNull();
	});

	test("closing the picker without a choice changes nothing", async () => {
		const sdk = installCastSdk();
		sdk.context.requestSession.mockRejectedValueOnce("cancel");
		const onHandoff = vi.fn();
		render(<PlayerWithButton onHandoff={onHandoff} />);
		openMenu();
		fireEvent.click(
			await screen.findByRole("button", { name: "Chromecast" }),
		);
		await waitFor(() =>
			expect(sdk.context.requestSession).toHaveBeenCalled(),
		);
		expect(createSession).not.toHaveBeenCalled();
		expect(onHandoff).not.toHaveBeenCalled();
		expect(screen.queryByRole("alert")).toBeNull();
	});

	test("a stream the TV cannot load explains the address problem", async () => {
		const sdk = installCastSdk();
		sdk.castSession.loadMedia.mockRejectedValueOnce("LOAD_FAILED");
		createSession.mockResolvedValueOnce(castSessionFor());
		render(<PlayerWithButton />);
		openMenu();
		fireEvent.click(
			await screen.findByRole("button", { name: "Chromecast" }),
		);
		expect((await screen.findByRole("alert")).textContent).toMatch(
			/could not load the video from 192\.168\.1\.20:3000/,
		);
		expect(stopSession).toHaveBeenCalledWith("cast-1", 615.4);
	});
});

describe("server address notes", () => {
	test("localhost can never reach the TV", () => {
		const note = castAddressNote(new URL("https://localhost/watch"));
		expect(note?.blocking).toBe(true);
		expect(note?.message).toMatch(/only this computer can reach/);
		expect(
			castAddressNote(new URL("http://127.0.0.1:3000/"))?.blocking,
		).toBe(true);
	});

	test("a private certificate gets a plain warning", () => {
		for (const address of [
			"https://192.168.1.20/",
			"https://kinora.lan/",
			"https://media/",
		]) {
			const note = castAddressNote(new URL(address));
			expect(note?.blocking).toBe(false);
			expect(note?.message).toMatch(/private certificate/);
		}
	});

	test("public domains and plain local addresses need no note", () => {
		expect(
			castAddressNote(new URL("https://media.example.com/")),
		).toBeNull();
		expect(
			castAddressNote(new URL("http://192.168.1.20:3000/")),
		).toBeNull();
	});
});

describe("AirPlay", () => {
	test("shows where Safari reports a receiver and opens its picker", async () => {
		const picker = vi.fn();
		const scope = window as unknown as Record<string, unknown>;
		scope.WebKitPlaybackTargetAvailabilityEvent = class {};
		(
			HTMLVideoElement.prototype as unknown as Record<string, unknown>
		).webkitShowPlaybackTargetPicker = picker;
		render(<PlayerWithButton />);
		const availability = new Event(
			"webkitplaybacktargetavailabilitychanged",
		);
		Object.assign(availability, { availability: "available" });
		act(() => {
			screen.getByTestId("video").dispatchEvent(availability);
		});
		openMenu();
		fireEvent.click(screen.getByRole("button", { name: "AirPlay" }));
		expect(picker).toHaveBeenCalledTimes(1);
		expect(screen.queryByRole("dialog", { name: "Play on" })).toBeNull();
	});

	test("is left out where the picker does not exist", () => {
		render(<PlayerWithButton />);
		openMenu();
		expect(screen.queryByRole("button", { name: "AirPlay" })).toBeNull();
	});
});
