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
	type MusicTrack,
} from "@/components/player/MusicPlayerContext";
import {
	createPlaybackSession,
	stopPlaybackSession,
	type PlaybackSession,
} from "@/lib/api/playback";
import { attachStream } from "@/lib/playback/attachStream";
import { getTrackGain } from "@/lib/api/musicLibrary";
import {
	clearGainCache,
	gainedVolume,
	gainFactor,
} from "@/lib/playback/replayGain";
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
vi.mock("@/lib/api/musicLibrary", async (importOriginal) => {
	const actual =
		await importOriginal<typeof import("@/lib/api/musicLibrary")>();
	return { ...actual, getTrackGain: vi.fn() };
});
vi.mock("@/lib/playback/capabilities", () => ({
	detectCapabilities: vi.fn(async () => ({ audioCodecs: ["flac"] })),
}));
vi.mock("@/lib/playback/attachStream", () => ({
	attachStream: vi.fn(async () => () => {}),
	preloadHls: vi.fn(),
}));

const createSession = vi.mocked(createPlaybackSession);
const stopSession = vi.mocked(stopPlaybackSession);
const attach = vi.mocked(attachStream);
const trackGain = vi.mocked(getTrackGain);

const TRACKS: MusicTrack[] = [1, 2, 3].map((id) => ({
	id,
	title: `Song ${id}`,
	artist: "Band",
	duration: 200,
}));

function sessionFor(mediaId: number): PlaybackSession {
	return {
		playSessionId: `s${mediaId}`,
		streamType: "file",
		streamUrl: `/stream/s${mediaId}/file?t=tok`,
		startPosition: 0,
	} as PlaybackSession;
}

function Starter() {
	const player = useMusicPlayer();
	return (
		<button onClick={() => player.playQueue(TRACKS, 0)}>start queue</button>
	);
}

function renderPlayer() {
	const utils = render(
		<MusicPlayerProvider>
			<Starter />
			<MusicPlayerBar />
		</MusicPlayerProvider>,
	);
	const [first, second] = Array.from(
		utils.container.querySelectorAll("audio"),
	) as HTMLAudioElement[];
	for (const element of [first, second])
		Object.defineProperty(element, "duration", {
			configurable: true,
			value: 200,
		});
	return { ...utils, first, second };
}

function timeUpdate(element: HTMLAudioElement, time: number) {
	act(() => {
		element.currentTime = time;
		element.dispatchEvent(new Event("timeupdate"));
	});
}

const requestedTracks = () =>
	createSession.mock.calls.map(([request]) => request.mediaId);

beforeAll(() => {
	stubMediaElements();
});

beforeEach(() => {
	clearGainCache();
	createSession.mockReset();
	createSession.mockImplementation(async (request) =>
		sessionFor(request.mediaId),
	);
	stopSession.mockClear();
	attach.mockClear();
	trackGain.mockReset();
	trackGain.mockImplementation(async (id) => ({
		mode: "track",
		gainDb: id === 1 ? -6 : id === 2 ? 3 : null,
	}));
});

describe("gapless playback", () => {
	test("loads the next track on the second element near the end and starts it there", async () => {
		const { first, second } = renderPlayer();
		fireEvent.click(screen.getByText("start queue"));
		await waitFor(() => expect(first.paused).toBe(false));
		expect(requestedTracks()).toEqual([1]);

		// Far from the end nothing loads ahead.
		timeUpdate(first, 60);
		expect(requestedTracks()).toEqual([1]);

		timeUpdate(first, 185);
		await waitFor(() => expect(requestedTracks()).toEqual([1, 2]));
		await waitFor(() =>
			expect(attach.mock.calls.some(([media]) => media === second)).toBe(
				true,
			),
		);
		// The preloaded track waits on its element until its turn.
		expect(second.paused).toBe(true);
		expect(screen.getByText("Song 1")).toBeTruthy();

		// Just before the end a timer starts the next track at the end itself.
		timeUpdate(first, 199.8);
		await waitFor(() => expect(second.paused).toBe(false));
		expect(await screen.findByText("Song 2")).toBeTruthy();
		// No second session opens for the track that was already loaded.
		expect(requestedTracks()).toEqual([1, 2]);

		// The finished track's session ends once its element reports the end.
		expect(stopSession).not.toHaveBeenCalledWith("s1", expect.anything());
		act(() => {
			first.dispatchEvent(new Event("ended"));
		});
		// The stop waits for the end report on its way, so it lands after it.
		await waitFor(() =>
			expect(stopSession).toHaveBeenCalledWith("s1", 199.8),
		);

		// Events of the element that is no longer playing leave the player alone.
		act(() => {
			first.dispatchEvent(new Event("pause"));
		});
		expect(screen.getByRole("button", { name: "Pause" })).toBeTruthy();

		// The track after that loads on the first element.
		timeUpdate(second, 190);
		await waitFor(() => expect(requestedTracks()).toEqual([1, 2, 3]));
		await waitFor(() =>
			expect(
				attach.mock.calls.filter(([media]) => media === first).length,
			).toBe(2),
		);
	});

	test("the ended event starts a loaded next track when the timer did not", async () => {
		const { first, second } = renderPlayer();
		fireEvent.click(screen.getByText("start queue"));
		await waitFor(() => expect(first.paused).toBe(false));
		timeUpdate(first, 190);
		await waitFor(() =>
			expect(attach.mock.calls.some(([media]) => media === second)).toBe(
				true,
			),
		);
		act(() => {
			first.dispatchEvent(new Event("ended"));
		});
		await waitFor(() => expect(second.paused).toBe(false));
		expect(await screen.findByText("Song 2")).toBeTruthy();
		expect(requestedTracks()).toEqual([1, 2]);
	});

	test("skipping to the loaded track plays it without a new session", async () => {
		const { first, second } = renderPlayer();
		fireEvent.click(screen.getByText("start queue"));
		await waitFor(() => expect(first.paused).toBe(false));
		timeUpdate(first, 190);
		await waitFor(() =>
			expect(attach.mock.calls.some(([media]) => media === second)).toBe(
				true,
			),
		);
		fireEvent.click(screen.getByRole("button", { name: "Next track" }));
		await waitFor(() => expect(second.paused).toBe(false));
		expect(requestedTracks()).toEqual([1, 2]);
		// The skipped track's session ends at the position it reached.
		expect(stopSession).toHaveBeenCalledWith("s1", 190);
	});

	test("jumping elsewhere drops the loaded track and ends its session", async () => {
		const { first, second } = renderPlayer();
		fireEvent.click(screen.getByText("start queue"));
		await waitFor(() => expect(first.paused).toBe(false));
		timeUpdate(first, 190);
		await waitFor(() =>
			expect(attach.mock.calls.some(([media]) => media === second)).toBe(
				true,
			),
		);
		fireEvent.click(screen.getByRole("button", { name: "Close player" }));
		await waitFor(() => expect(stopSession).toHaveBeenCalledWith("s2", 0));
	});
});

describe("ReplayGain", () => {
	test("turns decibels into a volume factor capped at full volume", () => {
		expect(gainFactor(null)).toBe(1);
		expect(gainFactor(0)).toBe(1);
		expect(gainFactor(-6)).toBeCloseTo(0.501, 3);
		expect(gainFactor(6)).toBeCloseTo(1.995, 3);
		expect(gainedVolume(0.5, gainFactor(-6))).toBeCloseTo(0.2506, 3);
		expect(gainedVolume(0.8, gainFactor(6))).toBe(1);
		expect(gainedVolume(0.4, gainFactor(3))).toBeCloseTo(0.565, 3);
	});

	test("sets each element's volume from its track's gain", async () => {
		const { first, second } = renderPlayer();
		fireEvent.click(screen.getByText("start queue"));
		await waitFor(() => expect(first.volume).toBeCloseTo(0.501, 3));
		expect(trackGain).toHaveBeenCalledWith(1);
		timeUpdate(first, 190);
		// A raising gain plays at full volume when the listener's volume is full.
		await waitFor(() => expect(trackGain).toHaveBeenCalledWith(2));
		await waitFor(() => expect(second.volume).toBe(1));
	});

	test("a failed gain request plays the track at the normal level", async () => {
		trackGain.mockRejectedValue(new Error("offline"));
		const { first } = renderPlayer();
		fireEvent.click(screen.getByText("start queue"));
		await waitFor(() => expect(first.paused).toBe(false));
		await waitFor(() => expect(trackGain).toHaveBeenCalled());
		expect(first.volume).toBe(1);
	});
});

describe("ReplayGain through Web Audio", () => {
	interface Node {
		kind: string;
		next: Node | null;
		gain: { value: number };
		threshold: { value: number };
		knee: { value: number };
		ratio: { value: number };
		attack: { value: number };
		release: { value: number };
		connect(target: Node): Node;
	}
	const node = (kind: string): Node => {
		const made: Node = {
			kind,
			next: null,
			gain: { value: 1 },
			threshold: { value: -24 },
			knee: { value: 30 },
			ratio: { value: 12 },
			attack: { value: 0.003 },
			release: { value: 0.25 },
			connect(target) {
				made.next = target;
				return target;
			},
		};
		return made;
	};
	const sources = new Map<HTMLMediaElement, Node>();
	class FakeAudioContext {
		state = "suspended";
		destination = node("destination");
		async resume() {
			this.state = "running";
		}
		createMediaElementSource(element: HTMLMediaElement) {
			if (sources.has(element)) throw new Error("already connected");
			const source = node("source");
			sources.set(element, source);
			return source;
		}
		createGain() {
			return node("gain");
		}
		createDynamicsCompressor() {
			return node("compressor");
		}
	}

	test("raises a quiet track past full volume on both elements", async () => {
		sources.clear();
		vi.stubGlobal("AudioContext", FakeAudioContext);
		try {
			const { first, second } = renderPlayer();
			fireEvent.click(screen.getByText("start queue"));
			await waitFor(() => expect(first.paused).toBe(false));
			await waitFor(() =>
				expect(sources.get(first)?.next?.gain.value).toBeCloseTo(
					gainFactor(-6),
					6,
				),
			);
			// The element itself plays at full volume once the graph carries the gain.
			expect(first.volume).toBe(1);
			const limiter = sources.get(first)?.next?.next;
			expect(limiter?.kind).toBe("compressor");
			expect(limiter?.next?.next?.kind).toBe("destination");

			timeUpdate(first, 190);
			await waitFor(() => expect(trackGain).toHaveBeenCalledWith(2));
			await waitFor(() =>
				expect(sources.get(second)?.next?.gain.value).toBeCloseTo(
					gainFactor(3),
					6,
				),
			);
			expect(sources.get(second)!.next!.gain.value).toBeGreaterThan(1);
			// Each element feeds the graph through one source only.
			expect(sources.size).toBe(2);
		} finally {
			vi.unstubAllGlobals();
		}
	});
});
