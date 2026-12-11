import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import WatchDetailView, {
	formatRuntime,
} from "@/components/watch/WatchDetailView";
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

const playQueue = vi.fn();
vi.mock("@/components/player/MusicPlayerContext", () => ({
	useMusicPlayer: () => ({ playQueue, current: null }),
	useMusicProgress: () => ({ position: 0, duration: 0 }),
}));

vi.mock("@/components/toast/ToastProvider", () => ({
	useToast: () => ({ success: vi.fn(), error: vi.fn(), info: vi.fn() }),
}));

const granted = new Set<string>();
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({
		hasPermission: (permission: string) => granted.has(permission),
	}),
}));

const get = vi.mocked(api.get);
const post = vi.mocked(api.post);
const put = vi.mocked(api.put);
const remove = vi.mocked(api.delete);

const EVERY_ACTION = {
	canDelete: true,
	canDownload: true,
	canAnalyze: true,
	canEditCollections: true,
};

const movie = {
	title: "Night Train",
	overview: "A sleeper car, one night, six strangers.",
	year: 2021,
	runtime: 112,
	genres: ["Drama", "Thriller"],
	keywords: ["train", "mystery"],
	certification: "PG-13",
	rating: 7.4,
	backdropPath: "/backdrop.jpg",
	posterPath: "/poster.jpg",
	trailerKey: "abc123",
	topCast: [
		{ id: 1, name: "Ada Stone", character: "Conductor", profilePath: null },
	],
	directors: [{ id: 2, name: "Lee Park" }],
	studios: ["North Rail"],
	progress: { position: 1800, duration: 6720, watched: false },
	collections: [{ id: 4, name: "Rail Stories" }],
	playable: true,
	inLibrary: true,
};

function answer(data: object) {
	get.mockImplementation(async () => ({ data }));
}

beforeEach(() => {
	granted.clear();
	get.mockReset();
	put.mockReset();
	post.mockReset();
	post.mockResolvedValue({ data: undefined });
	remove.mockReset();
	remove.mockResolvedValue({ data: undefined });
	playQueue.mockReset();
});

function openMore(title: string) {
	fireEvent.click(screen.getByRole("button", { name: `More for ${title}` }));
	return screen.getByRole("menu");
}

describe("Watch detail page", () => {
	test("shows the movie facts, chips and resume actions", async () => {
		answer(movie);
		renderWithClient(<WatchDetailView mediaType="movie" id={7} />);
		expect(
			await screen.findByRole("heading", { name: "Night Train" }),
		).toBeTruthy();
		expect(screen.getByText("PG-13")).toBeTruthy();
		expect(screen.getByText("1h 52m")).toBeTruthy();
		expect(screen.getByText("Thriller")).toBeTruthy();
		expect(screen.getByText("mystery")).toBeTruthy();
		expect(screen.getByText("Ada Stone")).toBeTruthy();
		expect(screen.getByText("Lee Park")).toBeTruthy();
		expect(
			screen
				.getByRole("link", { name: /Resume from 30:00/ })
				.getAttribute("href"),
		).toBe("/play/movie/7");
		expect(
			screen
				.getByRole("link", { name: /Play from start/ })
				.getAttribute("href"),
		).toBe("/play/movie/7?t=0");
		expect(
			screen
				.getByRole("link", { name: "Rail Stories" })
				.getAttribute("href"),
		).toBe("/watch/collections/4");
	});

	test("opens the trailer in a dialog that Escape closes", async () => {
		answer(movie);
		renderWithClient(<WatchDetailView mediaType="movie" id={7} />);
		fireEvent.click(await screen.findByRole("button", { name: /Trailer/ }));
		const frame = await screen.findByTitle("Trailer for Night Train");
		expect(frame.getAttribute("src")).toContain(
			"youtube-nocookie.com/embed/abc123",
		);
		fireEvent.keyDown(document, { key: "Escape" });
		expect(screen.queryByTitle("Trailer for Night Train")).toBeNull();
	});

	test("marks the movie watched", async () => {
		answer(movie);
		renderWithClient(<WatchDetailView mediaType="movie" id={7} />);
		fireEvent.click(
			await screen.findByRole("button", { name: /Mark watched/ }),
		);
		await waitFor(() =>
			expect(post).toHaveBeenCalledWith("/playback/watched", {
				mediaType: "movie",
				mediaId: 7,
				watched: true,
			}),
		);
	});

	test("lists the episodes of the season holding the next episode", async () => {
		answer({
			title: "Harbor Lights",
			genres: [],
			next: {
				mediaType: "episode",
				id: 22,
				title: "S2E2 The Tide",
				resumePosition: 0,
			},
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
							progress: {
								position: 3000,
								duration: 3000,
								watched: true,
							},
							playable: true,
						},
					],
				},
				{
					seasonNumber: 2,
					title: null,
					episodes: [
						{
							id: 22,
							mediaType: "episode",
							seasonNumber: 2,
							episodeNumber: 2,
							title: "The Tide",
							overview: "Storm season.",
							stillPath: null,
							runtime: 48,
							airDate: null,
							progress: null,
							playable: true,
						},
						{
							id: 23,
							mediaType: "episode",
							seasonNumber: 2,
							episodeNumber: 3,
							title: "Low Water",
							overview: null,
							stillPath: null,
							runtime: null,
							airDate: null,
							progress: null,
							playable: false,
						},
					],
				},
			],
		});
		renderWithClient(<WatchDetailView mediaType="show" id={9} />);
		expect(
			(
				await screen.findByRole("link", { name: /Play S2E2 The Tide/ })
			).getAttribute("href"),
		).toBe("/play/episode/22");
		expect(screen.getByText("The Tide")).toBeTruthy();
		expect(screen.getByText("Storm season.")).toBeTruthy();
		expect(screen.getByText("Not in the library yet")).toBeTruthy();
		expect(screen.queryByText("Arrival")).toBeNull();
		expect(
			screen
				.getByRole("link", { name: "Play Episode 2, The Tide" })
				.getAttribute("href"),
		).toBe("/play/episode/22");
		expect(
			screen.queryByRole("link", { name: "Play Episode 3, Low Water" }),
		).toBeNull();

		fireEvent.click(
			screen.getByRole("button", {
				name: "Mark as watched Episode 2, The Tide",
			}),
		);
		await waitFor(() =>
			expect(post).toHaveBeenCalledWith("/playback/watched", {
				mediaType: "episode",
				mediaId: 22,
				watched: true,
			}),
		);
	});

	test("episodes without a still show a frame of their file, and episodes without a file keep the placeholder", async () => {
		const episode = {
			mediaType: "episode",
			seasonNumber: 1,
			overview: null,
			runtime: 40,
			airDate: null,
			progress: null,
		};
		answer({
			title: "Pioneer Valley",
			genres: [],
			next: null,
			seasons: [
				{
					seasonNumber: 1,
					title: null,
					episodes: [
						{
							...episode,
							id: 31,
							episodeNumber: 1,
							title: "Landing",
							stillPath: null,
							frameUrl: "/stream/frames/5/720.webp?v=k&t=t",
							playable: true,
						},
						{
							...episode,
							id: 32,
							episodeNumber: 2,
							title: "Signal",
							stillPath: "/signal.jpg",
							frameUrl: null,
							playable: true,
						},
						{
							...episode,
							id: 33,
							episodeNumber: 3,
							title: "Silence",
							stillPath: null,
							frameUrl: null,
							playable: false,
						},
					],
				},
			],
		});
		renderWithClient(<WatchDetailView mediaType="show" id={12} />);
		const landing = await screen.findByRole("link", {
			name: "Play Episode 1, Landing",
		});
		expect(
			landing.querySelector("[data-frame-image]")?.getAttribute("src"),
		).toBe("/stream/frames/5/720.webp?v=k&t=t");
		const signal = screen.getByRole("link", {
			name: "Play Episode 2, Signal",
		});
		expect(signal.querySelector("[data-frame-image]")).toBeNull();
		expect(signal.querySelector("img")?.getAttribute("src")).toContain(
			"/signal.jpg",
		);
		const silence = screen.getByText("Silence").closest("li");
		expect(silence?.querySelector("img")).toBeNull();
	});

	test("plays album tracks through the music player", async () => {
		answer({
			title: "Blue Hours",
			artist: "The Lanterns",
			posterPath: "https://cdn-images.dzcdn.net/images/cover.jpg",
			tracks: [
				{
					id: 101,
					title: "Opening",
					trackNumber: 1,
					discNumber: 1,
					duration: 200,
					artist: null,
					explicit: false,
					playable: true,
				},
				{
					id: 102,
					title: "Missing",
					trackNumber: 2,
					discNumber: 1,
					duration: 180,
					artist: null,
					explicit: false,
					playable: false,
				},
				{
					id: 103,
					title: "Closing",
					trackNumber: 3,
					discNumber: 1,
					duration: 240,
					artist: null,
					explicit: true,
					playable: true,
				},
			],
		});
		renderWithClient(<WatchDetailView mediaType="album" id={5} />);
		fireEvent.click(
			await screen.findByRole("button", { name: "Play Closing" }),
		);
		expect(playQueue).toHaveBeenCalledWith(
			[
				expect.objectContaining({
					id: 101,
					album: "Blue Hours",
					artist: "The Lanterns",
				}),
				expect.objectContaining({ id: 103 }),
			],
			1,
		);
		expect(
			(
				screen.getByRole("button", {
					name: "Play Missing",
				}) as HTMLButtonElement
			).disabled,
		).toBe(true);
		fireEvent.click(screen.getByRole("button", { name: /Play album/ }));
		expect(playQueue).toHaveBeenLastCalledWith(expect.any(Array), 0);
	});

	test("explains when the title cannot be shown", async () => {
		get.mockRejectedValue(new Error("not found"));
		renderWithClient(<WatchDetailView mediaType="movie" id={404} />);
		expect(
			await screen.findByText("This title is not available."),
		).toBeTruthy();
	});

	test("formats runtimes", () => {
		expect(formatRuntime(48)).toBe("48m");
		expect(formatRuntime(120)).toBe("2h");
		expect(formatRuntime(null)).toBeNull();
	});

	test("admins find the intro and credits from the More menu", async () => {
		granted.add("system.settings");
		get.mockImplementation(async (url: string) =>
			url.startsWith("/media-analysis/")
				? {
						data: {
							mediaType: "movie",
							mediaId: 7,
							files: [
								{
									fileId: 3,
									path: "/movies/Night Train/Night Train.mkv",
									markers: [
										{
											kind: "credits",
											start: 6500,
											end: 6720,
											confidence: 0.9,
											source: "blackframes",
										},
									],
									thumbnails: null,
									analysis: {
										analyzedAt: "2026-12-02T01:00:00Z",
										error: null,
										peers: 0,
										stale: false,
										thumbnailsRequestedAt: null,
										thumbnailsError: null,
									},
								},
							],
						},
					}
				: { data: { ...movie, actions: EVERY_ACTION } },
		);
		post.mockResolvedValue({ data: { queued: true, files: 1 } });
		renderWithClient(<WatchDetailView mediaType="movie" id={7} />);
		await screen.findByRole("heading", { name: "Night Train" });
		const menu = openMore("Night Train");
		fireEvent.click(
			within(menu).getByRole("menuitem", {
				name: "Find intro and credits",
			}),
		);
		await waitFor(() =>
			expect(post).toHaveBeenCalledWith("/media-analysis/movie/7"),
		);
		const dialog = await screen.findByRole("dialog", {
			name: "Video analysis",
		});
		expect(dialog.textContent).toContain("1 file is queued.");
		expect(await screen.findByText("Credits")).toBeTruthy();
		expect(screen.getByText("1:48:20 to 1:52:00")).toBeTruthy();
		expect(
			screen.getByText("black frames and silence, 90% sure"),
		).toBeTruthy();
		fireEvent.keyDown(document, { key: "Escape" });
		expect(screen.queryByRole("dialog")).toBeNull();
	});

	test("the More menu offers only what the account and profile allow", async () => {
		answer(movie);
		renderWithClient(<WatchDetailView mediaType="movie" id={7} />);
		await screen.findByRole("heading", { name: "Night Train" });
		const menu = openMore("Night Train");
		expect(
			within(menu)
				.getAllByRole("menuitem")
				.map((entry) => entry.textContent),
		).toEqual(["Audio and subtitles", "Media info"]);
		expect(
			screen.queryByRole("button", { name: /Analyze now/ }),
		).toBeNull();
	});

	test("the More menu lists every action in order for an admin", async () => {
		answer({ ...movie, actions: EVERY_ACTION });
		renderWithClient(<WatchDetailView mediaType="movie" id={7} />);
		await screen.findByRole("heading", { name: "Night Train" });
		const menu = openMore("Night Train");
		expect(
			within(menu)
				.getAllByRole("menuitem")
				.map((entry) => entry.textContent),
		).toEqual([
			"Add to collection",
			"Audio and subtitles",
			"Media info",
			"Find intro and credits",
			"Download to device",
			"Delete",
		]);
	});

	test("hero shows badges, tagline, ends at time and the buttons in order", async () => {
		answer({
			...movie,
			tagline: "Six strangers, one night.",
			badges: ["4K", "Dolby Vision", "Atmos", "5.1"],
			duration: 6720,
			keywords: [
				"train",
				"mystery",
				"night",
				"strangers",
				"sleeper car",
				"conductor",
				"storm",
				"border",
				"passport",
				"secret",
			],
		});
		renderWithClient(<WatchDetailView mediaType="movie" id={7} />);
		await screen.findByRole("heading", { name: "Night Train" });
		for (const badge of ["4K", "Dolby Vision", "Atmos", "5.1"])
			expect(screen.getByText(badge)).toBeTruthy();
		expect(screen.getByText("Six strangers, one night.")).toBeTruthy();
		expect(await screen.findByText(/^Ends at /)).toBeTruthy();

		const themes = screen.getByRole("list", { name: "Themes" });
		expect(within(themes).getAllByRole("link")).toHaveLength(8);
		expect(
			within(themes)
				.getByRole("link", { name: "sleeper car" })
				.getAttribute("href"),
		).toBe("/watch/movies?keyword=sleeper%20car");
		fireEvent.click(
			within(themes).getByRole("button", { name: "Show 2 more themes" }),
		);
		expect(within(themes).getAllByRole("link")).toHaveLength(10);

		const play = screen.getByRole("link", { name: /Resume from 30:00/ });
		const row = play.parentElement!;
		const labels = Array.from(
			row.querySelectorAll<HTMLElement>(
				":scope > a, :scope > button, :scope > span > button",
			),
		).map(
			(element) =>
				element.getAttribute("aria-label") ?? element.textContent,
		);
		expect(labels).toEqual([
			"Resume from 30:00",
			"Play from start",
			"Trailer",
			"Mark watched",
			"Add Night Train to Up Later",
			"More for Night Train",
		]);
	});

	test("media info lists the file and its tracks", async () => {
		get.mockImplementation(async (url: string) =>
			url === "/watch/media-info/movie/7"
				? {
						data: {
							files: [
								{
									fileId: 3,
									fileName: "Night Train.mkv",
									path: "/movies/Night Train/Night Train.mkv",
									container: "MKV",
									size: 2147483648,
									duration: 6720,
									bitrate: 24000000,
									badges: ["4K", "HDR10"],
									video: {
										codec: "HEVC",
										profile: "Main 10",
										width: 3840,
										height: 2160,
										resolution: "4K",
										hdr: "HDR10",
										dolbyVisionProfile: null,
										bitDepth: 10,
										frameRate: 23.976,
										bitrate: null,
									},
									audioTracks: [
										{
											index: 1,
											language: "en",
											title: null,
											codec: "EAC3",
											profile: null,
											channels: 6,
											channelLayout: "5.1",
											bitrate: null,
											default: true,
										},
									],
									subtitleTracks: [
										{
											index: 2,
											language: "fr",
											title: null,
											codec: "SUBRIP",
											forced: true,
											hearingImpaired: false,
											default: false,
											external: false,
										},
									],
								},
							],
						},
					}
				: { data: movie },
		);
		renderWithClient(<WatchDetailView mediaType="movie" id={7} />);
		await screen.findByRole("heading", { name: "Night Train" });
		fireEvent.click(
			within(openMore("Night Train")).getByRole("menuitem", {
				name: "Media info",
			}),
		);
		const dialog = await screen.findByRole("dialog", {
			name: "Media info",
		});
		expect(
			await within(dialog).findByText(
				"/movies/Night Train/Night Train.mkv",
			),
		).toBeTruthy();
		expect(within(dialog).getByText("HEVC Main 10")).toBeTruthy();
		expect(within(dialog).getByText("3840 x 2160 (4K)")).toBeTruthy();
		expect(within(dialog).getByText("24.0 Mbps")).toBeTruthy();
		expect(
			within(dialog).getByText("English, EAC3 5.1, default"),
		).toBeTruthy();
		expect(within(dialog).getByText("French, SUBRIP, forced")).toBeTruthy();
	});

	test("audio and subtitles save the movie's own choice", async () => {
		get.mockImplementation(async (url: string) => {
			if (url === "/playback/show-preferences/movie/7")
				return {
					data: {
						showType: "movie",
						showId: 7,
						autoplayNext: null,
						profileAutoplayNext: true,
						effectiveAutoplayNext: true,
						audioLanguage: null,
						subtitle: null,
					},
				};
			if (url === "/watch/media-info/movie/7")
				return {
					data: {
						files: [
							{
								fileName: "Night Train.mkv",
								badges: [],
								video: null,
								audioTracks: [
									{ index: 1, language: "en", default: true },
									{
										index: 2,
										language: "ja",
										default: false,
									},
								],
								subtitleTracks: [
									{
										index: 3,
										language: "en",
										forced: false,
										hearingImpaired: true,
									},
								],
							},
						],
					},
				};
			return { data: movie };
		});
		put.mockImplementation(async (_url: string, body: unknown) => ({
			data: body,
		}));
		renderWithClient(<WatchDetailView mediaType="movie" id={7} />);
		await screen.findByRole("heading", { name: "Night Train" });
		fireEvent.click(
			within(openMore("Night Train")).getByRole("menuitem", {
				name: "Audio and subtitles",
			}),
		);
		const dialog = await screen.findByRole("dialog", {
			name: "Audio and subtitles",
		});
		fireEvent.click(
			await within(dialog).findByRole("button", { name: "Audio" }),
		);
		fireEvent.click(screen.getByRole("option", { name: "Japanese" }));
		fireEvent.click(
			within(dialog).getByRole("button", { name: "Subtitles" }),
		);
		fireEvent.click(screen.getByRole("option", { name: "English, SDH" }));
		fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
		await waitFor(() =>
			expect(put).toHaveBeenCalledWith(
				"/playback/show-preferences/movie/7",
				{
					audioLanguage: "ja",
					subtitle: {
						enabled: true,
						language: "en",
						forced: false,
						hearingImpaired: true,
					},
				},
			),
		);
	});

	test("adds the title to a manual collection and makes a new one", async () => {
		get.mockImplementation(async (url: string) =>
			url === "/watch/collections"
				? {
						data: {
							collections: [
								{
									id: 4,
									name: "Rail Stories",
									kind: "manual",
									canEdit: true,
									itemCount: 3,
								},
								{
									id: 5,
									name: "Weekend",
									kind: "manual",
									canEdit: true,
									itemCount: 1,
								},
								{
									id: 6,
									name: "Smart picks",
									kind: "smart",
									canEdit: true,
									itemCount: 9,
								},
								{
									id: 7,
									name: "Locked",
									kind: "manual",
									canEdit: false,
									itemCount: 2,
								},
							],
						},
					}
				: { data: { ...movie, actions: EVERY_ACTION } },
		);
		post.mockResolvedValue({ data: { id: 12, name: "Late trains" } });
		renderWithClient(<WatchDetailView mediaType="movie" id={7} />);
		await screen.findByRole("heading", { name: "Night Train" });
		fireEvent.click(
			within(openMore("Night Train")).getByRole("menuitem", {
				name: "Add to collection",
			}),
		);
		const dialog = await screen.findByRole("dialog", {
			name: "Add to collection",
		});
		const listed = await within(dialog).findByRole("list", {
			name: "Collections",
		});
		expect(
			within(listed)
				.getAllByRole("button")
				.map((button) => button.getAttribute("aria-pressed")),
		).toEqual(["true", "false"]);
		fireEvent.click(
			within(listed).getByRole("button", { name: /Weekend/ }),
		);
		await waitFor(() =>
			expect(post).toHaveBeenCalledWith("/watch/collections/5/items", {
				mediaType: "movie",
				id: 7,
			}),
		);
		fireEvent.click(
			within(listed).getByRole("button", { name: /Rail Stories/ }),
		);
		await waitFor(() =>
			expect(remove).toHaveBeenCalledWith(
				"/watch/collections/4/items/movie/7",
			),
		);
		fireEvent.change(within(dialog).getByLabelText("New collection name"), {
			target: { value: "Late trains" },
		});
		fireEvent.click(within(dialog).getByRole("button", { name: "Create" }));
		await waitFor(() =>
			expect(post).toHaveBeenCalledWith(
				"/watch/collections",
				expect.objectContaining({
					name: "Late trains",
					kind: "manual",
					items: [{ mediaType: "movie", id: 7 }],
				}),
			),
		);
	});

	test("delete asks first and removes the files only when ticked", async () => {
		answer({ ...movie, actions: EVERY_ACTION });
		renderWithClient(<WatchDetailView mediaType="movie" id={7} />);
		await screen.findByRole("heading", { name: "Night Train" });
		fireEvent.click(
			within(openMore("Night Train")).getByRole("menuitem", {
				name: "Delete",
			}),
		);
		const dialog = await screen.findByRole("dialog", {
			name: "Delete movie",
		});
		fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
		expect(remove).not.toHaveBeenCalled();
		expect(
			screen.queryByRole("dialog", { name: "Delete movie" }),
		).toBeNull();

		fireEvent.click(
			within(openMore("Night Train")).getByRole("menuitem", {
				name: "Delete",
			}),
		);
		const again = await screen.findByRole("dialog", {
			name: "Delete movie",
		});
		fireEvent.click(within(again).getByLabelText(/Also delete the files/));
		fireEvent.click(within(again).getByRole("button", { name: "Delete" }));
		await waitFor(() =>
			expect(remove).toHaveBeenCalledWith("/movies/7/delete", {
				params: { delete_files: true },
			}),
		);
	});

	test("lists the title's bookmarks and clips", async () => {
		get.mockImplementation(async (url: string) =>
			url === "/watch/item/movie/7/moments"
				? {
						data: {
							bookmarks: [
								{
									id: 1,
									mediaType: "movie",
									mediaId: 7,
									position: 754,
									note: "The reveal",
									createdAt: null,
									episodeCode: null,
								},
							],
							clips: [
								{
									id: 2,
									title: "Border crossing",
									mediaType: "movie",
									mediaId: 7,
									start: 100,
									duration: 30,
									mine: true,
									owner: "me",
								},
							],
						},
					}
				: { data: movie },
		);
		renderWithClient(<WatchDetailView mediaType="movie" id={7} />);
		const bookmark = await screen.findByRole("link", {
			name: /The reveal/,
		});
		expect(bookmark.getAttribute("href")).toBe("/play/movie/7?t=754");
		expect(
			screen
				.getByRole("link", { name: /Border crossing/ })
				.getAttribute("href"),
		).toBe("/watch/clips");
	});

	test("shows shuffle the series and episodes have their own More menu", async () => {
		get.mockImplementation(async (url: string) =>
			url === "/watch/shuffle"
				? { data: { items: [] } }
				: {
						data: {
							title: "Harbor Lights",
							genres: [],
							playable: true,
							actions: EVERY_ACTION,
							next: {
								mediaType: "episode",
								id: 22,
								title: "S1E2 The Tide",
								resumePosition: 0,
							},
							seasons: [
								{
									seasonNumber: 1,
									title: null,
									episodes: [
										{
											id: 22,
											mediaType: "episode",
											seasonNumber: 1,
											episodeNumber: 2,
											title: "The Tide",
											overview: null,
											stillPath: null,
											runtime: 48,
											airDate: null,
											progress: null,
											playable: true,
										},
									],
								},
							],
						},
					},
		);
		renderWithClient(<WatchDetailView mediaType="show" id={9} />);
		fireEvent.click(
			await screen.findByRole("button", {
				name: "Shuffle Harbor Lights",
			}),
		);
		await waitFor(() =>
			expect(get).toHaveBeenCalledWith("/watch/shuffle", {
				params: { scope: "show", value: "9", mediaType: undefined },
			}),
		);
		const menu = openMore("episode 2, The Tide");
		expect(
			within(menu)
				.getAllByRole("menuitem")
				.map((entry) => entry.textContent),
		).toEqual([
			"Mark as watched",
			"Play from start",
			"Media info",
			"Find intro and credits",
		]);
		expect(
			within(menu)
				.getByRole("menuitem", { name: "Play from start" })
				.getAttribute("href"),
		).toBe("/play/episode/22?t=0");
		fireEvent.keyDown(document, { key: "Escape" });
		const showMenu = openMore("Harbor Lights");
		expect(
			within(showMenu)
				.getAllByRole("menuitem")
				.map((entry) => entry.textContent),
		).toContain("Download season 1 to device");
	});

	test("sets autoplay for the show and forgets remembered tracks", async () => {
		const preferences = {
			showType: "show",
			showId: 9,
			autoplayNext: null,
			profileAutoplayNext: true,
			effectiveAutoplayNext: true,
			audioLanguage: "ja",
			subtitle: {
				enabled: true,
				language: "en",
				forced: false,
				hearingImpaired: true,
			},
		};
		get.mockImplementation(async (url: string) =>
			url.startsWith("/playback/show-preferences/")
				? { data: preferences }
				: { data: { title: "Harbor Lights", genres: [], seasons: [] } },
		);
		put.mockImplementation(async (_url: string, body: unknown) => ({
			data: { ...preferences, ...(body as object) },
		}));
		renderWithClient(<WatchDetailView mediaType="show" id={9} />);
		expect(
			await screen.findByText(
				"Remembered: Audio Japanese, Subtitles English (SDH)",
			),
		).toBeTruthy();
		fireEvent.click(
			screen.getByRole("button", {
				name: "Autoplay next episode for this show",
			}),
		);
		fireEvent.click(
			screen.getByRole("option", { name: "Off for this show" }),
		);
		await waitFor(() =>
			expect(put).toHaveBeenCalledWith(
				"/playback/show-preferences/show/9",
				{ autoplayNext: false },
			),
		);
		fireEvent.click(
			screen.getByRole("button", { name: "Forget track choices" }),
		);
		await waitFor(() =>
			expect(put).toHaveBeenLastCalledWith(
				"/playback/show-preferences/show/9",
				{ audioLanguage: null, subtitle: null },
			),
		);
		await waitFor(() =>
			expect(screen.queryByText(/Remembered/)).toBeNull(),
		);
	});
});
