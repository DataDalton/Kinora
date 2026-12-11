import {
	fireEvent,
	render,
	screen,
	waitFor,
	within,
} from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import WatchDetailView from "@/components/watch/WatchDetailView";
import PlayerSettingsPanel from "@/components/player/PlayerSettingsPanel";
import { playHref } from "@/components/player/PlayButtons";
import type { PlaybackSession, PlaybackVersion } from "@/lib/api/playback";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => {
	const client = {
		get: vi.fn(),
		post: vi.fn(),
		put: vi.fn(),
		patch: vi.fn(),
		delete: vi.fn(),
	};
	return { default: client, api: client };
});
vi.mock("next/navigation", () => ({
	useRouter: () => ({ push: vi.fn(), replace: vi.fn(), back: vi.fn() }),
	usePathname: () => "/watch",
}));
vi.mock("@/components/player/MusicPlayerContext", () => ({
	useMusicPlayer: () => ({ playQueue: vi.fn(), current: null }),
	useMusicProgress: () => ({ position: 0, duration: 0 }),
}));
vi.mock("@/components/toast/ToastProvider", () => ({
	useToast: () => ({ success: vi.fn(), error: vi.fn(), info: vi.fn() }),
}));
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({ hasPermission: () => false }),
}));
const CAPABILITIES = { videoCodecs: ["h264"], audioCodecs: ["aac"] };
vi.mock("@/lib/playback/capabilities", () => ({
	detectCapabilities: async () => CAPABILITIES,
}));

const get = vi.mocked(api.get);
const post = vi.mocked(api.post);
const put = vi.mocked(api.put);

const VERSIONS: PlaybackVersion[] = [
	{
		fileId: 41,
		label: "1080p · DTS-HD MA 5.1 · 14.2 GB",
		resolution: "1080p",
		hdr: null,
		audio: "DTS-HD MA 5.1",
		edition: null,
		sizeBytes: 15_247_000_000,
		recorded: true,
	},
	{
		fileId: 42,
		label: "4K Dolby Vision · TrueHD 7.1 Atmos · Extended · 58.2 GB",
		resolution: "4K",
		hdr: "Dolby Vision",
		audio: "TrueHD 7.1 Atmos",
		edition: "Extended",
		sizeBytes: 62_490_000_000,
		recorded: false,
	},
];

const movie = {
	title: "Night Train",
	overview: null,
	year: 2021,
	runtime: 112,
	genres: [],
	keywords: [],
	topCast: [],
	directors: [],
	studios: [],
	progress: { position: 1800, duration: 6720, watched: false },
	collections: [],
	playable: true,
	inLibrary: true,
	versions: VERSIONS,
};

function versionsAnswer(
	defaultFileId: number,
	rememberedFileId: number | null,
) {
	return {
		mediaType: "movie",
		mediaId: 7,
		versions: VERSIONS,
		defaultFileId,
		rememberedFileId,
		remembered: null,
	};
}

beforeEach(() => {
	get.mockReset();
	post.mockReset();
	put.mockReset();
});

describe("Version choice", () => {
	test("play links carry the version when one is given", () => {
		expect(playHref("movie", 7)).toBe("/play/movie/7");
		expect(playHref("movie", 7, 0)).toBe("/play/movie/7?t=0");
		expect(playHref("movie", 7, undefined, 42)).toBe(
			"/play/movie/7?file=42",
		);
		expect(playHref("episode", 3, 0, 9)).toBe("/play/episode/3?t=0&file=9");
	});

	test("the movie detail shows the version this device plays and plays a picked one", async () => {
		get.mockImplementation(async () => ({ data: movie }));
		let remembered: number | null = null;
		post.mockImplementation(async (url: string) => {
			expect(url).toBe("/playback/versions");
			return { data: versionsAnswer(42, remembered) };
		});
		put.mockImplementation(async (_url: string, body: unknown) => {
			remembered = (body as { fileId: number | null }).fileId;
			return {
				data: {
					mediaType: "movie",
					mediaId: 7,
					rememberedFileId: remembered,
					remembered: null,
				},
			};
		});
		renderWithClient(<WatchDetailView mediaType="movie" id={7} />);

		const dropdown = await screen.findByRole("button", { name: "Version" });
		await waitFor(() =>
			expect(dropdown.textContent).toContain("4K Dolby Vision"),
		);
		expect(post).toHaveBeenCalledWith("/playback/versions", {
			mediaType: "movie",
			mediaId: 7,
			capabilities: CAPABILITIES,
		});
		expect(
			screen
				.getByRole("link", { name: /Resume from 30:00/ })
				.getAttribute("href"),
		).toBe("/play/movie/7?file=42");

		// The dropdown sits after Up Later and before the More button.
		const row = dropdown.closest("div.flex-wrap") as HTMLElement;
		const controls = Array.from(row.querySelectorAll("a, button")).map(
			(element) =>
				element.getAttribute("aria-label") ?? element.textContent,
		);
		const versionAt = controls.indexOf("Version");
		expect(versionAt).toBe(controls.length - 2);
		expect(controls[controls.length - 1]).toBe("More for Night Train");

		fireEvent.click(dropdown);
		const list = screen.getByRole("listbox", { name: "Version" });
		expect(within(list).getAllByRole("option")).toHaveLength(2);
		fireEvent.click(within(list).getByText(VERSIONS[0].label));
		await waitFor(() =>
			expect(put).toHaveBeenCalledWith(
				"/playback/versions/movie/7/choice",
				{ fileId: 41 },
			),
		);
		await waitFor(() =>
			expect(
				screen
					.getByRole("link", { name: /Resume from 30:00/ })
					.getAttribute("href"),
			).toBe("/play/movie/7?file=41"),
		);
		expect(
			screen
				.getByRole("link", { name: /Play from start/ })
				.getAttribute("href"),
		).toBe("/play/movie/7?t=0&file=41");

		// A remembered choice can be dropped, so the device picks again.
		fireEvent.click(screen.getByRole("button", { name: "Version" }));
		fireEvent.click(
			within(screen.getByRole("listbox")).getByText(
				"Choose automatically",
			),
		);
		await waitFor(() =>
			expect(put).toHaveBeenLastCalledWith(
				"/playback/versions/movie/7/choice",
				{ fileId: null },
			),
		);
	});

	test("a movie with one file shows no version dropdown and asks for no versions", async () => {
		get.mockImplementation(async () => ({
			data: { ...movie, versions: [] },
		}));
		renderWithClient(<WatchDetailView mediaType="movie" id={7} />);
		await screen.findByRole("heading", { name: "Night Train" });
		expect(screen.queryByRole("button", { name: "Version" })).toBeNull();
		expect(post).not.toHaveBeenCalledWith(
			"/playback/versions",
			expect.anything(),
		);
	});

	test("an episode's menu picks its version and plays it", async () => {
		const episodeVersions = VERSIONS.map((version) => ({
			...version,
			edition: null,
		}));
		get.mockImplementation(async () => ({
			data: {
				title: "Harbor Lights",
				genres: [],
				keywords: [],
				topCast: [],
				directors: [],
				studios: [],
				collections: [],
				next: null,
				playable: true,
				inLibrary: true,
				seasons: [
					{
						seasonNumber: 1,
						title: null,
						episodes: [
							{
								id: 11,
								mediaType: "episode",
								seasonNumber: 1,
								episodeNumber: 1,
								title: "Arrival",
								overview: null,
								stillPath: null,
								runtime: 50,
								airDate: null,
								progress: null,
								playable: true,
								versions: episodeVersions,
							},
							{
								id: 12,
								mediaType: "episode",
								seasonNumber: 1,
								episodeNumber: 2,
								title: "Departure",
								overview: null,
								stillPath: null,
								runtime: 50,
								airDate: null,
								progress: null,
								playable: true,
								versions: [],
							},
						],
					},
				],
			},
		}));
		post.mockImplementation(async () => ({
			data: {
				...versionsAnswer(41, null),
				mediaType: "episode",
				mediaId: 11,
				versions: episodeVersions,
			},
		}));
		put.mockResolvedValue({
			data: {
				mediaType: "episode",
				mediaId: 11,
				rememberedFileId: 42,
				remembered: null,
			},
		});
		renderWithClient(<WatchDetailView mediaType="show" id={9} />);

		fireEvent.click(
			await screen.findByRole("button", {
				name: "More for episode 2, Departure",
			}),
		);
		expect(
			within(screen.getByRole("menu")).queryByText("Choose version"),
		).toBeNull();
		fireEvent.keyDown(screen.getByRole("menu"), { key: "Escape" });

		fireEvent.click(
			screen.getByRole("button", { name: "More for episode 1, Arrival" }),
		);
		fireEvent.click(
			within(screen.getByRole("menu")).getByText("Choose version"),
		);
		const dialog = await screen.findByRole("dialog", { name: "Version" });
		await waitFor(() =>
			expect(
				within(dialog)
					.getByRole("radio", { name: /1080p/ })
					.getAttribute("aria-checked"),
			).toBe("true"),
		);
		expect(
			within(dialog)
				.getByRole("link", { name: /Play this version/ })
				.getAttribute("href"),
		).toBe("/play/episode/11?file=41");
		fireEvent.click(
			within(dialog).getByRole("radio", { name: /4K Dolby Vision/ }),
		);
		await waitFor(() =>
			expect(put).toHaveBeenCalledWith(
				"/playback/versions/episode/11/choice",
				{ fileId: 42 },
			),
		);
	});
});

describe("Player settings", () => {
	const session = {
		playSessionId: "s1",
		fileId: 41,
		versions: VERSIONS,
		video: null,
		audioTracks: [],
		subtitleTracks: [],
	} as unknown as PlaybackSession;

	test("the Version entry lists the versions and switches to a picked one", () => {
		const onVersionChange = vi.fn();
		render(
			<PlayerSettingsPanel
				session={session}
				request={{}}
				onClose={vi.fn()}
				onQualityChange={vi.fn()}
				onVersionChange={onVersionChange}
			/>,
		);
		const dropdown = screen.getByRole("button", { name: "Version" });
		expect(dropdown.textContent).toContain(VERSIONS[0].label);
		fireEvent.click(dropdown);
		const list = screen.getByRole("listbox", { name: "Version" });
		fireEvent.click(within(list).getByText(VERSIONS[0].label));
		expect(onVersionChange).not.toHaveBeenCalled();
		fireEvent.click(screen.getByRole("button", { name: "Version" }));
		fireEvent.click(
			within(screen.getByRole("listbox")).getByText(VERSIONS[1].label),
		);
		expect(onVersionChange).toHaveBeenCalledWith(42);
	});

	test("a session with one file shows no Version entry", () => {
		render(
			<PlayerSettingsPanel
				session={{ ...session, versions: [] }}
				request={{}}
				onClose={vi.fn()}
				onQualityChange={vi.fn()}
				onVersionChange={vi.fn()}
			/>,
		);
		expect(screen.queryByRole("button", { name: "Version" })).toBeNull();
	});
});
