import {
	act,
	fireEvent,
	render,
	screen,
	waitFor,
	within,
} from "@testing-library/react";
import { beforeAll, beforeEach, describe, expect, test, vi } from "vitest";
import VideoPlayer from "@/components/player/VideoPlayer";
import {
	createPlaybackSession,
	type PlaybackSession,
	type PlaybackSubtitleTrack,
} from "@/lib/api/playback";
import {
	downloadSubtitle,
	getSubtitleSyncStatus,
	saveSubtitleOffset,
	saveSubtitleStyle,
	searchSubtitles,
	startSubtitleSync,
} from "@/lib/api/subtitles";
import { getActiveProfile } from "@/lib/api/watch";
import {
	createAssRenderer,
	createPgsRenderer,
} from "@/lib/playback/subtitles/renderers";
import { stubMediaElements } from "../mediaElementStub";

vi.mock("@/lib/api/playback", async (importOriginal) => {
	const actual = await importOriginal<typeof import("@/lib/api/playback")>();
	return {
		...actual,
		createPlaybackSession: vi.fn(),
		stopPlaybackSession: vi.fn(() => Promise.resolve()),
		reportProgress: vi.fn(() => Promise.resolve()),
	};
});
vi.mock("@/lib/api/subtitles", async (importOriginal) => {
	const actual = await importOriginal<typeof import("@/lib/api/subtitles")>();
	return {
		...actual,
		searchSubtitles: vi.fn(),
		downloadSubtitle: vi.fn(),
		startSubtitleSync: vi.fn(),
		getSubtitleSyncStatus: vi.fn(),
		saveSubtitleOffset: vi.fn(
			(_target: unknown, track: number, offsetMs: number) =>
				Promise.resolve({
					fileId: 12,
					track,
					trackKey: `stream:${track}`,
					offsetMs,
				}),
		),
		saveSubtitleStyle: vi.fn(() => Promise.resolve()),
	};
});
vi.mock("@/lib/api/watch", async (importOriginal) => {
	const actual = await importOriginal<typeof import("@/lib/api/watch")>();
	return { ...actual, getActiveProfile: vi.fn() };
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

const createSession = vi.mocked(createPlaybackSession);
const search = vi.mocked(searchSubtitles);
const download = vi.mocked(downloadSubtitle);
const startSync = vi.mocked(startSubtitleSync);
const syncStatus = vi.mocked(getSubtitleSyncStatus);
const saveOffset = vi.mocked(saveSubtitleOffset);
const saveStyle = vi.mocked(saveSubtitleStyle);
const activeProfile = vi.mocked(getActiveProfile);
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

const TRACKS: PlaybackSubtitleTrack[] = [
	track({ index: 3, url: "/stream/s1/subs/3.vtt?t=tok", offsetMs: 500 }),
	track({
		index: 4,
		title: "English SDH",
		hearingImpaired: true,
		url: "/stream/s1/subs/4.vtt?t=tok",
	}),
	track({
		index: 5,
		language: "jpn",
		codec: "ass",
		format: "ass",
		url: "/stream/s1/subs/5.vtt?t=tok",
		assUrl: "/stream/s1/subs/5.ass?t=tok",
	}),
	track({
		index: 6,
		language: "jpn",
		codec: "hdmv_pgs_subtitle",
		format: "pgs",
		forced: true,
		supUrl: "/stream/s1/subs/6.sup?t=tok",
	}),
];

function makeSession(
	overrides: Partial<PlaybackSession> = {},
): PlaybackSession {
	return {
		playSessionId: "s1",
		method: "direct",
		reasons: [],
		streamType: "file",
		streamUrl: "/stream/s1/file?t=tok",
		duration: 3600,
		startPosition: 0,
		media: {
			mediaType: "movie",
			mediaId: 7,
			title: "The Movie",
			subtitle: null,
			posterUrl: null,
			backdropUrl: null,
		},
		video: { codec: "h264", width: 1920, height: 1080, hdrType: null },
		audioTracks: [],
		subtitleTracks: TRACKS,
		chapters: [],
		selectedAudioIndex: null,
		selectedSubtitleIndex: 3,
		next: null,
		fontsUrl: "/stream/s1/fonts?t=tok",
		subtitleStyle: {
			size: "medium",
			color: "#ffffff",
			background: "shadow",
			position: "bottom",
		},
		...overrides,
	};
}

function renderPlayer() {
	const utils = render(
		<VideoPlayer
			mediaType="movie"
			mediaId={7}
			fileId={12}
			onExit={vi.fn()}
			onNext={vi.fn()}
		/>,
	);
	const video = utils.container.querySelector("video") as HTMLVideoElement;
	return { ...utils, video };
}

function pressKey(key: string) {
	act(() => {
		fireEvent.keyDown(document.body, { key });
	});
}

// jsdom never loads <track> files, so tests hand the video a text track list of their own.
function stubTextTracks(tracks: Array<Record<string, unknown>>) {
	Object.defineProperty(HTMLVideoElement.prototype, "textTracks", {
		configurable: true,
		get: () =>
			Object.assign([...tracks], {
				addEventListener: vi.fn(),
				removeEventListener: vi.fn(),
			}),
	});
}

function unstubTextTracks() {
	delete (HTMLVideoElement.prototype as { textTracks?: unknown }).textTracks;
}

function trackGroup(dialog: HTMLElement) {
	return within(dialog).getByRole("radiogroup", { name: "Subtitle track" });
}

function subtitlesButton() {
	return screen.getByRole("button", { name: /^Audio and subtitles, / });
}

async function openMenu(
	tab?: "Audio" | "Subtitles" | "Style" | "Sync" | "Second subtitle",
) {
	fireEvent.click(subtitlesButton());
	const dialog = await screen.findByRole("dialog", {
		name: "Audio and subtitles",
	});
	if (tab) fireEvent.click(within(dialog).getByRole("tab", { name: tab }));
	return dialog;
}

// The track option whose text holds every given part, such as its name and a badge.
function trackOption(dialog: HTMLElement, ...parts: string[]) {
	const found = within(trackGroup(dialog))
		.getAllByRole("radio")
		.find((option) =>
			parts.every((part) => option.textContent?.includes(part)),
		);
	if (!found) throw new Error(`No track option with ${parts.join(", ")}`);
	return found;
}

beforeAll(() => {
	stubMediaElements();
});

beforeEach(() => {
	createSession.mockReset();
	search.mockReset();
	download.mockReset();
	startSync.mockReset();
	syncStatus.mockReset();
	saveOffset.mockClear();
	saveStyle.mockClear();
	activeProfile.mockReset();
	assRenderer.mockReset();
	pgsRenderer.mockReset();
	assRenderer.mockResolvedValue({ setOffset: vi.fn(), destroy: vi.fn() });
	pgsRenderer.mockResolvedValue({ setOffset: vi.fn(), destroy: vi.fn() });
	document.head
		.querySelectorAll("style[data-subtitle-style]")
		.forEach((element) => element.remove());
});

describe("subtitle menu", () => {
	test("lists tracks by language with forced and SDH labels", async () => {
		createSession.mockResolvedValueOnce(makeSession());
		renderPlayer();
		await screen.findByText("The Movie");
		const dialog = await openMenu();

		expect(within(dialog).getAllByText("English").length).toBeGreaterThan(
			0,
		);
		expect(within(dialog).getAllByText("Japanese").length).toBeGreaterThan(
			0,
		);
		const options = within(trackGroup(dialog)).getAllByRole("radio", {
			checked: false,
		});
		expect(options.length).toBeGreaterThan(0);
		const selected = within(trackGroup(dialog)).getByRole("radio", {
			checked: true,
		});
		expect(selected.textContent).toContain("English");
		expect(selected.textContent).toContain("SRT");
		expect(selected.textContent).not.toMatch(/subrip/i);
		const sdh = trackOption(dialog, "English SDH");
		expect(sdh.textContent).toContain("SDH");
		const pgs = trackOption(dialog, "Japanese Forced");
		expect(pgs.textContent).toContain("PGS");
		expect(pgs.textContent).toContain("Picture");
		expect(pgs.textContent).not.toMatch(/HDMV/i);
		expect(
			within(dialog)
				.getByRole("tab", { name: "Subtitles" })
				.getAttribute("aria-selected"),
		).toBe("true");
	});

	test("ASS tracks start JASSUB with the session fonts and PGS tracks start libpgs", async () => {
		createSession.mockResolvedValueOnce(makeSession());
		const { container } = renderPlayer();
		await screen.findByText("The Movie");
		const dialog = await openMenu();

		fireEvent.click(trackOption(dialog, "Japanese", "Styled"));
		await waitFor(() => expect(assRenderer).toHaveBeenCalledTimes(1));
		expect(assRenderer.mock.calls[0][0]).toMatchObject({
			url: "/stream/s1/subs/5.ass?t=tok",
			fontsUrl: "/stream/s1/fonts?t=tok",
			offsetSeconds: 0,
		});
		const overlay = container.querySelector(
			'[data-testid="subtitle-overlay"]',
		) as HTMLElement;
		expect(
			overlay.querySelector('canvas[data-subtitle-renderer="ass"]'),
		).toBeTruthy();

		fireEvent.click(trackOption(dialog, "Japanese Forced", "Picture"));
		await waitFor(() => expect(pgsRenderer).toHaveBeenCalledTimes(1));
		expect(pgsRenderer.mock.calls[0][0]).toMatchObject({
			url: "/stream/s1/subs/6.sup?t=tok",
		});
		const assHandle = await assRenderer.mock.results[0].value;
		expect(assHandle.destroy).toHaveBeenCalled();
		expect(
			overlay.querySelector('canvas[data-subtitle-renderer="pgs"]'),
		).toBeTruthy();
		expect(
			overlay.querySelector('canvas[data-subtitle-renderer="ass"]'),
		).toBeNull();
		// A PGS track no longer needs a new stream from the server.
		expect(createSession).toHaveBeenCalledTimes(1);
	});

	test("a failed JASSUB setup falls back to the WebVTT version", async () => {
		createSession.mockResolvedValueOnce(
			makeSession({ selectedSubtitleIndex: 5 }),
		);
		assRenderer.mockRejectedValueOnce(new Error("no OffscreenCanvas"));
		const textTrack = { id: "sub-5", mode: "disabled", cues: null };
		stubTextTracks([textTrack]);
		try {
			renderPlayer();
			await screen.findByText("The Movie");
			await waitFor(() => expect(assRenderer).toHaveBeenCalled());
			await waitFor(() => expect(textTrack.mode).toBe("showing"));
		} finally {
			unstubTextTracks();
		}
	});

	test("searches online and downloads a result that then shows", async () => {
		createSession.mockResolvedValueOnce(makeSession());
		search.mockResolvedValue([
			{
				id: "os-1",
				provider: "opensubtitles",
				language: "en",
				releaseName: "The.Movie.2024.1080p",
				hearingImpaired: false,
				forced: false,
				score: 90,
				matchesRelease: true,
			},
		]);
		download.mockResolvedValueOnce(
			track({
				index: 20,
				title: "The.Movie.2024.1080p",
				external: true,
				url: "/stream/s1/subs/20.vtt?t=tok",
			}),
		);
		const { container } = renderPlayer();
		await screen.findByText("The Movie");
		const dialog = await openMenu();

		fireEvent.click(
			within(dialog).getByRole("button", { name: "Search online" }),
		);
		expect(
			await within(dialog).findByText("The.Movie.2024.1080p"),
		).toBeTruthy();
		expect(search).toHaveBeenCalledWith(
			{ mediaType: "movie", mediaId: 7 },
			"en",
		);
		expect(within(dialog).getByText("Matches this release")).toBeTruthy();

		fireEvent.click(
			within(dialog).getByRole("button", {
				name: "Download The.Movie.2024.1080p from opensubtitles",
			}),
		);
		expect(await within(dialog).findByText("Added")).toBeTruthy();
		expect(download).toHaveBeenCalledWith(
			{ mediaType: "movie", mediaId: 7, playSessionId: "s1" },
			"os-1",
		);
		expect(container.querySelector('track[id="sub-20"]')).toBeTruthy();

		fireEvent.click(
			within(dialog).getByRole("button", { name: "Back to subtitles" }),
		);
		const selected = within(trackGroup(dialog)).getByRole("radio", {
			checked: true,
		});
		expect(selected.textContent).toContain("The.Movie.2024.1080p");
	});

	test("sync shows progress and switches to the synced track", async () => {
		createSession.mockResolvedValueOnce(makeSession());
		startSync.mockResolvedValueOnce({
			taskId: "task-1",
			state: "running",
			progress: null,
			track: null,
			error: null,
		});
		syncStatus
			.mockResolvedValueOnce({
				taskId: "task-1",
				state: "running",
				progress: 0.4,
				track: null,
				error: null,
			})
			.mockResolvedValueOnce({
				taskId: "task-1",
				state: "done",
				progress: 1,
				track: track({
					index: 30,
					title: "English synced",
					url: "/stream/s1/subs/30.vtt?t=tok",
				}),
				error: null,
			});
		renderPlayer();
		await screen.findByText("The Movie");
		const dialog = await openMenu("Sync");

		fireEvent.click(
			within(dialog).getByRole("button", { name: "Sync to audio" }),
		);
		await waitFor(() =>
			expect(startSync).toHaveBeenCalledWith(
				{
					mediaType: "movie",
					mediaId: 7,
					fileId: 12,
					playSessionId: "s1",
				},
				3,
			),
		);
		expect(
			await within(dialog).findByText(
				"Matching the subtitles to the audio, 40%",
				undefined,
				{ timeout: 3000 },
			),
		).toBeTruthy();
		expect(
			within(dialog)
				.getByRole("progressbar", { name: "Sync progress" })
				.getAttribute("aria-valuenow"),
		).toBe("40");
		expect(
			await within(dialog).findByText(
				"Synced. The new track is showing.",
				undefined,
				{ timeout: 3000 },
			),
		).toBeTruthy();
		fireEvent.click(within(dialog).getByRole("tab", { name: "Subtitles" }));
		const selected = within(trackGroup(dialog)).getByRole("radio", {
			checked: true,
		});
		expect(selected.textContent).toContain("Synced");
	});

	test("the delay starts from the saved value and saves per track", async () => {
		createSession.mockResolvedValueOnce(makeSession());
		renderPlayer();
		await screen.findByText("The Movie");
		const dialog = await openMenu("Sync");

		const slider = within(dialog).getByRole("slider", {
			name: "Subtitle delay",
		}) as HTMLInputElement;
		expect(slider.value).toBe("500");
		expect(slider.min).toBe("-10000");
		expect(slider.max).toBe("10000");
		expect(slider.step).toBe("50");

		fireEvent.change(slider, { target: { value: "-1250" } });
		const field = within(dialog).getByRole("spinbutton", {
			name: "Subtitle delay in seconds",
		}) as HTMLInputElement;
		expect(field.value).toBe("-1.25");
		await waitFor(() =>
			expect(saveOffset).toHaveBeenCalledWith(
				{
					mediaType: "movie",
					mediaId: 7,
					fileId: 12,
					playSessionId: "s1",
				},
				3,
				-1250,
			),
		);

		fireEvent.change(field, { target: { value: "2.33" } });
		fireEvent.keyDown(field, { key: "Enter" });
		expect(slider.value).toBe("2350");
		await waitFor(() =>
			expect(saveOffset).toHaveBeenLastCalledWith(
				expect.anything(),
				3,
				2350,
			),
		);

		fireEvent.click(
			within(dialog).getByRole("button", {
				name: "Show subtitles 0.5 seconds later",
			}),
		);
		expect(slider.value).toBe("2850");
		fireEvent.click(
			within(dialog).getByRole("button", {
				name: "Show subtitles 0.05 seconds earlier",
			}),
		);
		expect(slider.value).toBe("2800");
		expect(
			within(dialog).getByTestId("subtitle-delay-readout").textContent,
		).toBe("+2.80 s");
		fireEvent.click(
			within(dialog).getByRole("button", { name: "Reset the delay" }),
		);
		expect(slider.value).toBe("0");
		await waitFor(() =>
			expect(saveOffset).toHaveBeenLastCalledWith(
				expect.anything(),
				3,
				0,
			),
		);
	});

	test("the delay shows the value the server stored", async () => {
		createSession.mockResolvedValueOnce(makeSession());
		saveOffset.mockImplementationOnce(async (_target, track) => ({
			fileId: 12,
			track,
			trackKey: "stream:3",
			offsetMs: 1000,
		}));
		renderPlayer();
		await screen.findByText("The Movie");
		const dialog = await openMenu("Sync");
		const slider = within(dialog).getByRole("slider", {
			name: "Subtitle delay",
		}) as HTMLInputElement;

		fireEvent.change(slider, { target: { value: "1250" } });
		expect(slider.value).toBe("1250");
		await waitFor(() => expect(slider.value).toBe("1000"));
		expect(saveOffset).toHaveBeenCalledWith(
			expect.objectContaining({ playSessionId: "s1" }),
			3,
			1250,
		);
	});

	test("the keys [ and ] nudge the delay and c toggles subtitles", async () => {
		createSession.mockResolvedValueOnce(makeSession());
		renderPlayer();
		await screen.findByText("The Movie");

		pressKey("]");
		expect(await screen.findByText("Subtitle delay +0.55 s")).toBeTruthy();
		pressKey("[");
		pressKey("[");
		expect(screen.getByText("Subtitle delay +0.45 s")).toBeTruthy();
		await waitFor(() =>
			expect(saveOffset).toHaveBeenCalledWith(expect.anything(), 3, 450),
		);

		expect(subtitlesButton().getAttribute("data-state")).toBe("on");
		expect(subtitlesButton().getAttribute("aria-label")).toBe(
			"Audio and subtitles, subtitles on",
		);
		pressKey("c");
		expect(subtitlesButton().getAttribute("data-state")).toBe("off");
		saveOffset.mockClear();
		pressKey("]");
		expect(screen.queryByText("Subtitle delay +0.50 s")).toBeNull();
		pressKey("c");
		expect(subtitlesButton().getAttribute("data-state")).toBe("on");
	});

	test("style changes update the cue rules and save to the profile", async () => {
		createSession.mockResolvedValueOnce(makeSession());
		activeProfile.mockResolvedValueOnce({ id: 2 } as Awaited<
			ReturnType<typeof getActiveProfile>
		>);
		renderPlayer();
		await screen.findByText("The Movie");
		const rules = () =>
			document.head.querySelector("style[data-subtitle-style]")
				?.textContent ?? "";
		expect(rules()).toContain("color: #ffffff");
		expect(rules()).toContain("font-size: 4vh");

		const dialog = await openMenu("Style");
		expect(
			within(dialog).getByTestId("subtitle-style-preview"),
		).toBeTruthy();
		fireEvent.click(within(dialog).getByRole("radio", { name: "Yellow" }));
		await waitFor(() =>
			expect(saveStyle).toHaveBeenCalledWith(2, {
				size: "medium",
				color: "#ffff00",
				background: "shadow",
				position: "bottom",
			}),
		);
		expect(rules()).toContain("video[data-subtitle-target]::cue");
		expect(rules()).toContain("color: #ffff00");

		fireEvent.click(
			within(dialog).getByRole("button", { name: "Subtitle size" }),
		);
		fireEvent.click(await screen.findByRole("option", { name: "Huge" }));
		await waitFor(() => expect(rules()).toContain("font-size: 6.8vh"));
		expect(saveStyle).toHaveBeenLastCalledWith(
			2,
			expect.objectContaining({ size: "huge", color: "#ffff00" }),
		);
		expect(activeProfile).toHaveBeenCalledTimes(1);
	});

	test("raised position and the delay move the showing WebVTT cues", async () => {
		createSession.mockResolvedValueOnce(
			makeSession({
				subtitleStyle: {
					size: "small",
					color: "#ffffff",
					background: "box",
					position: "raised",
				},
			}),
		);
		const cue = { startTime: 10, endTime: 12, line: "auto" };
		const textTrack = {
			id: "sub-3",
			mode: "disabled",
			cues: [cue],
		};
		stubTextTracks([textTrack]);
		try {
			renderPlayer();
			await screen.findByText("The Movie");
			await waitFor(() => expect(textTrack.mode).toBe("showing"));
			expect(cue).toMatchObject({
				startTime: 10.5,
				endTime: 12.5,
				line: -4,
			});
		} finally {
			unstubTextTracks();
		}
	});

	test("Escape closes the subtitle menu before leaving the player", async () => {
		createSession.mockResolvedValueOnce(makeSession());
		const onExit = vi.fn();
		render(
			<VideoPlayer
				mediaType="movie"
				mediaId={7}
				onExit={onExit}
				onNext={vi.fn()}
			/>,
		);
		await screen.findByText("The Movie");
		await openMenu();
		act(() => {
			fireEvent.keyDown(document, { key: "Escape" });
		});
		expect(
			screen.queryByRole("dialog", { name: "Audio and subtitles" }),
		).toBeNull();
		expect(onExit).not.toHaveBeenCalled();
	});
});
