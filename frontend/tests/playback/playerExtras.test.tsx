import {
	act,
	fireEvent,
	render,
	renderHook,
	screen,
	waitFor,
	within,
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
import api from "@/lib/api";
import VideoPlayer from "@/components/player/VideoPlayer";
import PlayerSettingsPanel from "@/components/player/PlayerSettingsPanel";
import SubtitleMenu from "@/components/player/SubtitleMenu";
import { DEFAULT_SUBTITLE_STYLE } from "@/lib/api/subtitles";
import SeekBar from "@/components/player/SeekBar";
import { clipSpan } from "@/components/player/ClipPanel";
import { trailerEnded } from "@/components/player/CinemaPreroll";
import { useSleepTimer } from "@/components/player/useSleepTimer";
import WatchCard from "@/components/watch/WatchCard";
import {
	createPlaybackSession,
	type PlaybackSession,
} from "@/lib/api/playback";
import { normalizeProfile, type WatchCard as Card } from "@/lib/api/watch";
import { ambientBackground, edgeColors } from "@/lib/playback/ambient";
import {
	SLEEP_FADE_SECONDS,
	sleepLabel,
	sleepState,
	startMinutes,
} from "@/lib/playback/sleepTimer";
import { prefetchPlayback, resetPrefetched } from "@/lib/playback/prefetch";
import { volumeStore } from "@/lib/playback/volumeStore";
import { renderWithClient } from "../renderWithClient";
import { stubMediaElements } from "./mediaElementStub";

vi.mock("@/lib/api", () => {
	const client = {
		get: vi.fn(),
		post: vi.fn(),
		patch: vi.fn(),
		put: vi.fn(),
		delete: vi.fn(),
	};
	return { default: client, api: client };
});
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
vi.mock("next/navigation", () => ({
	useRouter: () => ({ push: vi.fn(), replace: vi.fn(), back: vi.fn() }),
	usePathname: () => "/watch",
}));
vi.mock("@/components/player/MusicPlayerContext", () => ({
	useMusicPlayer: () => ({
		playQueue: vi.fn(),
		current: null,
		stopSession: vi.fn(),
	}),
	useMusicProgress: () => ({ position: 0, duration: 0 }),
}));

const createSession = vi.mocked(createPlaybackSession);
const get = vi.mocked(api.get);
const post = vi.mocked(api.post);

function makeSession(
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
			posterUrl: "https://image.tmdb.org/t/p/w500/poster.jpg",
			backdropUrl: null,
		},
		video: { codec: "h264", width: 1920, height: 1080, hdrType: "SDR" },
		audioTracks: [],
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
				vttUrl: "/stream/first/subs/3.vtt?t=tok",
			},
			{
				index: 4,
				language: "spa",
				title: null,
				codec: "subrip",
				forced: false,
				default: false,
				external: false,
				url: "/stream/first/subs/4.vtt?t=tok",
				vttUrl: "/stream/first/subs/4.vtt?t=tok",
			},
		],
		chapters: [],
		selectedAudioIndex: null,
		selectedSubtitleIndex: null,
		next: null,
		...overrides,
	};
}

beforeAll(() => {
	stubMediaElements();
});

beforeEach(() => {
	createSession.mockReset();
	get.mockReset();
	post.mockReset();
	sessionStorage.clear();
	volumeStore.set({ volume: 1, muted: false });
});

afterEach(() => {
	vi.useRealTimers();
});

describe("sleep timer", () => {
	test("fades over the last seconds and runs out", () => {
		const timer = startMinutes(15, 0);
		expect(sleepState(timer, 0, 0, null)).toMatchObject({
			volumeFactor: 1,
			done: false,
			secondsLeft: 900,
		});
		const fading = sleepState(
			timer,
			(900 - SLEEP_FADE_SECONDS / 2) * 1000,
			0,
			null,
		);
		expect(fading.volumeFactor).toBeCloseTo(0.5);
		expect(sleepState(timer, 900_000, 0, null)).toMatchObject({
			volumeFactor: 0,
			done: true,
		});
	});

	test("a timer that ends with the item follows the position", () => {
		expect(sleepState({ kind: "item" }, 0, 100, null).done).toBe(false);
		expect(
			sleepState({ kind: "item" }, 0, 1390, 1400).volumeFactor,
		).toBeCloseTo(10 / SLEEP_FADE_SECONDS);
		expect(sleepState({ kind: "item" }, 0, 1400, 1400).done).toBe(true);
		expect(sleepState(null, 0, 0, 10)).toMatchObject({
			volumeFactor: 1,
			done: false,
		});
	});

	test("labels count minutes and then seconds", () => {
		expect(sleepLabel(null)).toBeNull();
		expect(sleepLabel(601)).toBe("11 min left");
		expect(sleepLabel(42.2)).toBe("43 s left");
	});

	test("the hook pauses once the minutes are over", () => {
		vi.useFakeTimers();
		const onDone = vi.fn();
		const { result } = renderHook(() =>
			useSleepTimer({ position: 0, endPosition: null, onDone }),
		);
		act(() => result.current.chooseMinutes(15));
		expect(result.current.timer?.kind).toBe("minutes");
		act(() => {
			vi.advanceTimersByTime(15 * 60_000 + 1000);
		});
		expect(onDone).toHaveBeenCalledTimes(1);
		expect(result.current.timer).toBeNull();
	});

	test("the hook reads no clock until a timer is chosen, so a page with it can be built ahead of time", () => {
		const clock = vi.spyOn(Date, "now");
		try {
			const { result } = renderHook(() =>
				useSleepTimer({
					position: 0,
					endPosition: null,
					onDone: () => {},
				}),
			);
			expect(clock).not.toHaveBeenCalled();
			expect(result.current.state.secondsLeft).toBeNull();
			act(() => result.current.chooseMinutes(15));
			expect(clock).toHaveBeenCalled();
			expect(result.current.state.secondsLeft).toBe(15 * 60);
		} finally {
			clock.mockRestore();
		}
	});
});

describe("ambient light", () => {
	test("edge colours average their bands and soften toward black", () => {
		const width = 10;
		const height = 10;
		const pixels = new Uint8ClampedArray(width * height * 4);
		for (let y = 0; y < height; y++)
			for (let x = 0; x < width; x++) {
				const index = (y * width + x) * 4;
				pixels[index] = y < 2 ? 200 : 0;
				pixels[index + 2] = x >= 8 ? 100 : 0;
				pixels[index + 3] = 255;
			}
		const colors = edgeColors(pixels, width, height);
		expect(colors.top).toEqual({ r: 200, g: 0, b: 20 });
		expect(colors.right.b).toBe(100);
		expect(colors.bottom.r).toBe(0);
		const background = ambientBackground(colors);
		expect(background).toContain("rgb(110, 0, 11)");
		expect(background.endsWith("#000")).toBe(true);
	});
});

describe("clips and cinema helpers", () => {
	test("a clip ends or starts at the moment and stays inside the video", () => {
		expect(clipSpan(100, 30, "ends", 1000)).toEqual({
			start: 70,
			duration: 30,
		});
		expect(clipSpan(10, 30, "ends", 1000)).toEqual({
			start: 0,
			duration: 30,
		});
		expect(clipSpan(990, 30, "starts", 1000)).toEqual({
			start: 970,
			duration: 30,
		});
		expect(clipSpan(5, 30, "starts", 20)).toEqual({
			start: 0,
			duration: 20,
		});
	});

	test("trailer end messages from the YouTube player are recognised", () => {
		expect(
			trailerEnded(JSON.stringify({ event: "onStateChange", info: 0 })),
		).toBe(true);
		expect(
			trailerEnded({ event: "infoDelivery", info: { playerState: 0 } }),
		).toBe(true);
		expect(
			trailerEnded(JSON.stringify({ event: "onStateChange", info: 1 })),
		).toBe(false);
		expect(trailerEnded("not json")).toBe(false);
	});
});

describe("player settings", () => {
	test("offer the sleep timer and leave subtitles and speed to their own controls", () => {
		const onMinutes = vi.fn();
		const onAtEnd = vi.fn();
		render(
			<PlayerSettingsPanel
				session={makeSession()}
				request={{}}
				onClose={() => {}}
				onQualityChange={() => {}}
				sleepTimer={null}
				onSleepMinutes={onMinutes}
				onSleepAtEnd={onAtEnd}
				sleepItemLabel="At the end of this episode"
			/>,
		);
		expect(screen.queryByRole("button", { name: "Subtitles" })).toBeNull();
		expect(
			screen.queryByRole("button", { name: "Second subtitle" }),
		).toBeNull();
		expect(
			screen.queryByRole("button", { name: "Playback speed" }),
		).toBeNull();

		fireEvent.click(screen.getByRole("button", { name: "Sleep timer" }));
		fireEvent.click(screen.getByRole("option", { name: "In 30 minutes" }));
		expect(onMinutes).toHaveBeenCalledWith(30);
		fireEvent.click(screen.getByRole("button", { name: "Sleep timer" }));
		expect(
			screen.getByRole("option", { name: "In 90 minutes" }),
		).toBeTruthy();
		fireEvent.click(
			screen.getByRole("option", { name: "At the end of this episode" }),
		);
		expect(onAtEnd).toHaveBeenCalledTimes(1);
	});

	test("the subtitle panel offers the second subtitle in its own tab", () => {
		const onSecond = vi.fn();
		const session = makeSession();
		render(
			<SubtitleMenu
				mediaType="episode"
				mediaId={1}
				playSessionId="s1"
				tracks={session.subtitleTracks}
				selectedIndex={3}
				onSelect={() => {}}
				onClose={() => {}}
				onTrackAdded={() => {}}
				preferredLanguage={null}
				syncJob={null}
				syncError={null}
				onSync={() => {}}
				offsetMs={0}
				onOffsetChange={() => {}}
				offsetError={null}
				style={DEFAULT_SUBTITLE_STYLE}
				onStyleChange={() => {}}
				styleSaving={false}
				styleError={null}
				rendererError={null}
				secondSubtitleIndex={null}
				onSecondSubtitleChange={onSecond}
			/>,
		);
		fireEvent.click(screen.getByRole("tab", { name: "Second subtitle" }));
		const group = screen.getByRole("radiogroup", {
			name: "Second subtitle",
		});
		// The same list as the subtitle tab, with the main subtitle greyed out.
		const choices = within(group).getAllByRole("radio");
		expect(choices.length).toBe(3);
		expect(choices[0].textContent).toBe("Off");
		const main = choices.find((choice) =>
			choice.textContent?.includes("Main subtitle"),
		);
		expect(main?.hasAttribute("disabled")).toBe(true);
		const open = choices.filter(
			(choice) =>
				choice !== choices[0] && !choice.hasAttribute("disabled"),
		);
		expect(open.length).toBe(1);
		fireEvent.click(open[0]);
		expect(onSecond).toHaveBeenCalledWith(4);
	});
});

describe("spoiler-free seek previews", () => {
	test("previews ahead of the playing moment are blurred", () => {
		render(
			<SeekBar
				currentTime={100}
				duration={1000}
				bufferedEnd={0}
				thumbnails={{
					interval: 10,
					columns: 10,
					rows: 10,
					tileWidth: 160,
					tileHeight: 90,
					sheets: ["/a.webp", "/b.webp"],
				}}
				onSeek={() => {}}
				hidePreviewsAfter={100}
			/>,
		);
		const slider = screen.getByRole("slider", { name: "Seek" });
		slider.getBoundingClientRect = () =>
			({
				left: 0,
				top: 0,
				width: 1000,
				height: 20,
				right: 1000,
				bottom: 20,
			}) as DOMRect;
		fireEvent.pointerMove(slider, { clientX: 50 });
		expect(
			screen.getByTestId("seek-thumbnail").hasAttribute("data-hidden"),
		).toBe(false);
		fireEvent.pointerMove(slider, { clientX: 600 });
		const ahead = screen.getByTestId("seek-thumbnail");
		expect(ahead.hasAttribute("data-hidden")).toBe(true);
		expect(ahead.style.filter).toContain("blur");
	});
});

describe("video player extras", () => {
	test("listen mode opens an audio only session and remembers it for the tab", async () => {
		createSession.mockResolvedValueOnce(makeSession());
		render(
			<VideoPlayer
				mediaType="episode"
				mediaId={7}
				onExit={() => {}}
				onNext={() => {}}
			/>,
		);
		await screen.findByText("Pilot");
		createSession.mockResolvedValueOnce(
			makeSession({
				playSessionId: "second",
				listen: true,
				method: "audio",
				streamType: "hls",
			}),
		);
		fireEvent.click(screen.getByRole("button", { name: "More" }));
		fireEvent.click(
			await screen.findByRole("menuitemcheckbox", {
				name: "Listen mode",
			}),
		);
		await waitFor(() => expect(createSession).toHaveBeenCalledTimes(2));
		expect(createSession.mock.calls[1][0]).toMatchObject({
			audioOnly: true,
		});
		expect(await screen.findByTestId("listen-mode")).toBeTruthy();
		fireEvent.click(screen.getByRole("button", { name: "More" }));
		expect(
			(
				await screen.findByRole("menuitemcheckbox", {
					name: "Listen mode",
				})
			).getAttribute("aria-checked"),
		).toBe("true");
		expect(sessionStorage.getItem("kinora.player.listen")).toBe("1");
	});

	test("the next item starts in listen mode when it was on", async () => {
		sessionStorage.setItem("kinora.player.listen", "1");
		createSession.mockResolvedValueOnce(makeSession({ listen: true }));
		render(
			<VideoPlayer
				mediaType="episode"
				mediaId={8}
				onExit={() => {}}
				onNext={() => {}}
			/>,
		);
		await waitFor(() => expect(createSession).toHaveBeenCalledTimes(1));
		expect(createSession.mock.calls[0][0]).toMatchObject({
			audioOnly: true,
		});
	});

	test("ambient light is drawn only for profiles that turned it on", async () => {
		createSession.mockResolvedValueOnce(
			makeSession({ ambientMode: false }),
		);
		const { container } = render(
			<VideoPlayer
				mediaType="episode"
				mediaId={7}
				onExit={() => {}}
				onNext={() => {}}
			/>,
		);
		await screen.findByText("Pilot");
		const root = container.firstElementChild as HTMLElement;
		expect(root.style.background).toBe("rgb(0, 0, 0)");
	});

	test("cinema mode plays trailers before a movie and Skip starts it", async () => {
		get.mockImplementation(async (url: string) => {
			if (url === "/profiles/active")
				return { data: { id: 1, name: "Sam", cinemaTrailers: 2 } };
			if (url === "/playback/cinema/7")
				return {
					data: {
						trailers: [
							{
								mediaType: "movie",
								id: 2,
								title: "Other Film",
								trailerKey: "abc123",
								backdropPath: null,
								posterPath: null,
							},
						],
					},
				};
			throw new Error(`No answer for ${url}`);
		});
		createSession.mockResolvedValueOnce(
			makeSession({
				media: {
					...makeSession().media,
					mediaType: "movie",
					title: "Feature",
				},
			}),
		);
		renderWithClient(
			<VideoPlayer
				mediaType="movie"
				mediaId={7}
				onExit={() => {}}
				onNext={() => {}}
			/>,
		);
		expect(await screen.findByTestId("cinema-preroll")).toBeTruthy();
		expect(
			screen.getByTitle("Trailer for Other Film").getAttribute("src"),
		).toContain("/embed/abc123");
		expect(createSession).not.toHaveBeenCalled();
		fireEvent.click(
			screen.getByRole("button", { name: "Skip to the movie" }),
		);
		await waitFor(() => expect(createSession).toHaveBeenCalledTimes(1));
		expect(screen.queryByTestId("cinema-preroll")).toBeNull();
	});

	test("a movie started at a given time skips cinema mode", async () => {
		get.mockImplementation(async () => {
			throw new Error("No request expected");
		});
		createSession.mockResolvedValueOnce(makeSession());
		renderWithClient(
			<VideoPlayer
				mediaType="movie"
				mediaId={7}
				startOverride={30}
				onExit={() => {}}
				onNext={() => {}}
			/>,
		);
		await waitFor(() => expect(createSession).toHaveBeenCalledTimes(1));
		expect(get).not.toHaveBeenCalledWith("/playback/cinema/7");
	});

	test("bookmarks open a panel that saves the moment", async () => {
		createSession.mockResolvedValueOnce(makeSession());
		get.mockImplementation(async (url: string) => {
			if (url === "/playback/bookmarks")
				return { data: { bookmarks: [] } };
			throw new Error(`No answer for ${url}`);
		});
		post.mockResolvedValue({ data: { id: 1 } });
		const { video } = (() => {
			const utils = renderWithClient(
				<VideoPlayer
					mediaType="episode"
					mediaId={7}
					onExit={() => {}}
					onNext={() => {}}
				/>,
			);
			return {
				video: utils.container.querySelector(
					"video",
				) as HTMLVideoElement,
			};
		})();
		await screen.findByText("Pilot");
		video.currentTime = 321;
		fireEvent.click(screen.getByRole("button", { name: "More" }));
		fireEvent.click(
			await screen.findByRole("menuitem", {
				name: "Bookmark this moment",
			}),
		);
		const note = await screen.findByRole("textbox", {
			name: "Bookmark note",
		});
		fireEvent.change(note, { target: { value: "The twist" } });
		fireEvent.click(screen.getByRole("button", { name: /Save 5:21/ }));
		await waitFor(() =>
			expect(post).toHaveBeenCalledWith("/playback/bookmarks", {
				mediaType: "episode",
				mediaId: 7,
				position: 321,
				note: "The twist",
			}),
		);
	});
});

describe("Watch mode spoilers and prefetching", () => {
	const episode: Card = {
		mediaType: "episode",
		id: 55,
		title: "Harbor Lights",
		subtitle: "S1E2 Storm",
		year: null,
		posterPath: "/poster.jpg",
		backdropPath: "/backdrop.jpg",
		stillPath: "/still.jpg",
		progress: null,
		playable: true,
		badge: null,
		show: { type: "show", id: 3, title: "Harbor Lights" },
	};

	test("unwatched episode stills are blurred for a profile that hides spoilers", async () => {
		get.mockImplementation(async (url: string) =>
			url === "/profiles/active"
				? { data: { id: 1, name: "Sam", spoilerFree: true } }
				: { data: {} },
		);
		renderWithClient(<WatchCard card={episode} variant="wide" />);
		await waitFor(() =>
			expect(
				screen
					.getByRole("link")
					.querySelector("img")
					?.hasAttribute("data-spoiler-hidden"),
			).toBe(true),
		);
	});

	test("watched episodes and other profiles show the still", async () => {
		get.mockImplementation(async (url: string) =>
			url === "/profiles/active"
				? { data: { id: 1, name: "Sam", spoilerFree: false } }
				: { data: {} },
		);
		renderWithClient(<WatchCard card={episode} variant="wide" />);
		await waitFor(() =>
			expect(get).toHaveBeenCalledWith("/profiles/active"),
		);
		expect(
			screen
				.getByRole("link")
				.querySelector("img")
				?.hasAttribute("data-spoiler-hidden"),
		).toBe(false);
	});

	test("a playable card prefetches its start after holding the focus", async () => {
		resetPrefetched();
		vi.useFakeTimers();
		get.mockResolvedValue({ data: {} });
		post.mockResolvedValue({
			data: { method: "remux", firstBytesUrl: null, prepared: true },
		});
		renderWithClient(<WatchCard card={episode} variant="wide" />);
		const link = screen.getByRole("link");
		fireEvent.focus(link);
		fireEvent.blur(link);
		await act(async () => {
			vi.advanceTimersByTime(500);
		});
		expect(post).not.toHaveBeenCalled();
		fireEvent.focus(link);
		await act(async () => {
			vi.advanceTimersByTime(500);
		});
		vi.useRealTimers();
		await waitFor(() =>
			expect(post).toHaveBeenCalledWith(
				"/playback/prefetch",
				expect.objectContaining({ mediaType: "episode", mediaId: 55 }),
			),
		);
	});

	test("first bytes are read once per item", async () => {
		resetPrefetched();
		post.mockResolvedValue({
			data: {
				method: "direct",
				firstBytesUrl: "/stream/x/file?t=1",
				bytes: 1024,
				prepared: false,
			},
		});
		const fetchMock = vi.fn(async () => new Response(new ArrayBuffer(8)));
		vi.stubGlobal("fetch", fetchMock);
		await prefetchPlayback("movie", 9);
		await prefetchPlayback("movie", 9);
		expect(post).toHaveBeenCalledTimes(1);
		expect(fetchMock).toHaveBeenCalledWith("/stream/x/file?t=1", {
			headers: { Range: "bytes=0-1023" },
		});
		vi.unstubAllGlobals();
	});

	test("profiles carry the player extras and the picture settings", () => {
		const profile = normalizeProfile({
			id: 2,
			name: "Ana",
			ambientMode: true,
			spoilerFree: true,
			cinemaTrailers: 2,
			hdrMode: "alwaysSdr",
			maxQuality: "720",
		});
		expect(profile).toMatchObject({
			ambientMode: true,
			spoilerFree: true,
			cinemaTrailers: 2,
			hdrMode: "alwaysSdr",
			maxQuality: "720",
		});
	});
});
