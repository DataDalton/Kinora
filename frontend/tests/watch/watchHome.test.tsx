import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import WatchHome from "@/components/watch/WatchHome";
import WatchCard, { cardVariantFor } from "@/components/watch/WatchCard";
import { rowPageHref, rowShuffleScope } from "@/components/watch/WatchRow";
import { watchImageUrl, type WatchCard as Card } from "@/lib/api/watch";
import { refreshWatchState } from "@/lib/api/watchState";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => {
	const client = {
		get: vi.fn(),
		post: vi.fn(),
		patch: vi.fn(),
		delete: vi.fn(),
	};
	return { default: client, api: client };
});

const toast = vi.hoisted(() => ({
	success: vi.fn(),
	error: vi.fn(),
	info: vi.fn(),
}));
vi.mock("@/components/toast/ToastProvider", () => ({ useToast: () => toast }));

const push = vi.fn();
vi.mock("next/navigation", () => ({
	useRouter: () => ({ push, replace: vi.fn(), back: vi.fn() }),
	usePathname: () => "/watch",
}));

const playQueue = vi.fn();
vi.mock("@/components/player/MusicPlayerContext", () => ({
	useMusicPlayer: () => ({ playQueue, current: null }),
	useMusicProgress: () => ({ position: 0, duration: 0 }),
}));

const get = vi.mocked(api.get);
const remove = vi.mocked(api.delete);

function card(overrides: Partial<Card>): Card {
	return {
		mediaType: "movie",
		id: 1,
		title: "Title",
		subtitle: null,
		year: 2020,
		posterPath: "/poster.jpg",
		backdropPath: "/backdrop.jpg",
		stillPath: null,
		progress: null,
		playable: true,
		badge: null,
		...overrides,
	};
}

const continueEpisode = card({
	mediaType: "episode",
	id: 55,
	title: "Pilot",
	subtitle: "S1E1 Pilot",
	stillPath: "/still.jpg",
	progress: { position: 600, duration: 2400, watched: false },
	show: { type: "show", id: 9, title: "Harbor Lights" },
});
const recentMovie = card({ id: 7, title: "Night Train", year: 2021 });

const home = {
	rows: [
		{
			id: "continue",
			title: "Continue Watching",
			kind: "continue",
			items: [continueEpisode],
			more: false,
		},
		{
			id: "recent-movies",
			title: "Recently added movies",
			kind: "recent",
			items: [recentMovie],
			more: false,
		},
		{
			id: "genre:Drama",
			title: "Drama",
			kind: "genre",
			items: [card({ id: 8, title: "Quiet Field" })],
			more: true,
		},
		{
			id: "recent-anime",
			title: "Empty",
			kind: "recent",
			items: [],
			more: false,
		},
	],
};

beforeEach(() => {
	get.mockReset();
	remove.mockReset();
	push.mockReset();
	playQueue.mockReset();
	get.mockImplementation(async (url: string, config?: unknown) => {
		if (url === "/watch/home") return { data: home };
		const params = (config as { params?: { fields?: string } } | undefined)
			?.params;
		if (url === "/watch/item/show/9" && params?.fields === "summary")
			return {
				data: {
					title: "Harbor Lights",
					overview: "A coastal town keeps a secret.",
				},
			};
		throw new Error(`unexpected ${url}`);
	});
});

describe("Watch home", () => {
	test("shows the hero for the first continue watching item with Resume", async () => {
		renderWithClient(<WatchHome />);
		expect(await screen.findByText("Continue watching")).toBeTruthy();
		expect(
			await screen.findByText("A coastal town keeps a secret."),
		).toBeTruthy();
		// The hero asks only for the summary, never the full series detail.
		expect(
			get.mock.calls.filter(([url]) => url === "/watch/item/show/9"),
		).toEqual([["/watch/item/show/9", { params: { fields: "summary" } }]]);
		const resume = screen.getByRole("link", { name: /Resume from 10:00/ });
		expect(resume.getAttribute("href")).toBe("/play/episode/55");
		expect(
			screen
				.getByRole("link", { name: /More info/ })
				.getAttribute("href"),
		).toBe("/watch/show/9");
	});

	test("renders non-empty rows in order and skips empty ones", async () => {
		renderWithClient(<WatchHome />);
		const headings = await screen.findAllByRole("heading", { level: 2 });
		expect(headings.map((heading) => heading.textContent)).toEqual([
			"Continue Watching",
			"Recently added movies",
			"Drama",
		]);
	});

	test("a refreshed home shows in its rows without reading the rows again", async () => {
		const { queryClient } = renderWithClient(<WatchHome />);
		await screen.findByRole("link", { name: /Night Train/ });
		const nextEpisode = {
			...continueEpisode,
			id: 56,
			title: "Second",
			subtitle: "S1E2 Second",
		};
		get.mockClear();
		get.mockImplementation(async (url: string) => {
			if (url === "/watch/home")
				return {
					data: {
						rows: [
							{ ...home.rows[0], items: [nextEpisode] },
							...home.rows.slice(1),
						],
					},
				};
			return { data: {} };
		});
		refreshWatchState(queryClient);
		await waitFor(() =>
			expect(
				document.querySelector('[data-card-id="episode:56"]'),
			).toBeTruthy(),
		);
		expect(
			document.querySelector('[data-card-id="episode:55"]'),
		).toBeNull();
		const urls = get.mock.calls.map(([url]) => url);
		expect(urls.filter((url) => url === "/watch/home")).toHaveLength(1);
		expect(urls.filter((url) => url.startsWith("/watch/row"))).toEqual([]);
	});

	test("a continue watching card leaves its row and nothing is marked watched", async () => {
		remove.mockResolvedValue({ data: null });
		renderWithClient(<WatchHome />);
		const button = await screen.findByRole("button", {
			name: "Remove Harbor Lights from Continue Watching",
		});
		// Only the continue row has the button.
		expect(
			screen.getAllByRole("button", {
				name: /from Continue Watching/,
			}),
		).toHaveLength(1);
		const homeReads = () =>
			get.mock.calls.filter(([url]) => url === "/watch/home").length;
		const before = homeReads();
		fireEvent.click(button);
		await waitFor(() =>
			expect(remove).toHaveBeenCalledWith(
				"/playback/continue/episode/55",
			),
		);
		await waitFor(() => expect(homeReads()).toBeGreaterThan(before));
		expect(
			button.closest<HTMLElement>(".watch-continue")?.style.display,
		).toBe("none");
		expect(vi.mocked(api.post)).not.toHaveBeenCalled();
		expect(push).not.toHaveBeenCalled();
	});

	test("a continue watching card the server keeps comes back with the reason", async () => {
		remove.mockRejectedValue({
			response: { data: { detail: "No permission to view shows" } },
		});
		renderWithClient(<WatchHome />);
		const button = await screen.findByRole("button", {
			name: "Remove Harbor Lights from Continue Watching",
		});
		fireEvent.click(button);
		await waitFor(() =>
			expect(toast.error).toHaveBeenCalledWith(
				"No permission to view shows",
			),
		);
		expect(
			button.closest<HTMLElement>(".watch-continue")?.style.display,
		).toBe("");
	});

	test("the end of a row loads the cards after the ones from the home screen", async () => {
		const observed: (() => void)[] = [];
		vi.stubGlobal(
			"IntersectionObserver",
			class {
				constructor(
					callback: (entries: { isIntersecting: boolean }[]) => void,
				) {
					observed.push(() => callback([{ isIntersecting: true }]));
				}
				observe() {}
				unobserve() {}
				disconnect() {}
			},
		);
		get.mockImplementation(async (url: string) => {
			if (url === "/watch/home") return { data: home };
			if (url.startsWith("/watch/row"))
				return {
					data: {
						items: [card({ id: 70, title: "Late Harvest" })],
						more: false,
					},
				};
			return { data: {} };
		});
		renderWithClient(<WatchHome />);
		await screen.findByText("Quiet Field");
		await waitFor(() => expect(observed.length).toBeGreaterThan(0));
		observed.at(-1)?.();
		await screen.findByText("Late Harvest");
		expect(screen.getByText("Quiet Field")).toBeTruthy();
		const call = get.mock.calls.find(([url]) =>
			url.startsWith("/watch/row"),
		);
		expect(JSON.stringify(call?.[1])).toContain('"offset":1');
		vi.unstubAllGlobals();
	});

	test("offers shuffle only on rows with a shuffle scope", async () => {
		renderWithClient(<WatchHome />);
		const shuffle = await screen.findByRole("button", {
			name: "Shuffle Drama",
		});
		expect(shuffle.getAttribute("data-tip")).toBe("Shuffle");
		expect(shuffle.textContent).toBe("");
		expect(
			screen.queryByRole("button", {
				name: "Shuffle Recently added movies",
			}),
		).toBeNull();
	});

	test("row headers open the row's page with an icon link", async () => {
		renderWithClient(<WatchHome />);
		const drama = await screen.findByRole("link", {
			name: "See all Drama",
		});
		expect(drama.getAttribute("href")).toBe("/watch/movies?genre=Drama");
		expect(drama.getAttribute("data-tip")).toBe("See all");
		expect(
			screen
				.getByRole("link", { name: "See all Recently added movies" })
				.getAttribute("href"),
		).toBe("/watch/movies?sort=added");
		expect(
			screen.queryByRole("link", { name: "See all Continue Watching" }),
		).toBeNull();
		expect(screen.queryByText("See all")).toBeNull();
	});

	test("shuffling a genre row queues its shuffle", async () => {
		get.mockImplementation(async (url: string, config?: unknown) => {
			if (url === "/watch/home") return { data: home };
			if (url === "/watch/shuffle")
				return {
					data: {
						items: [
							card({ id: 41, title: "One" }),
							card({ id: 42, title: "Two" }),
						],
					},
				};
			const params = (
				config as { params?: { fields?: string } } | undefined
			)?.params;
			if (url === "/watch/item/show/9" && params?.fields === "summary")
				return { data: { title: "Harbor Lights" } };
			throw new Error(`unexpected ${url}`);
		});
		renderWithClient(<WatchHome />);
		fireEvent.click(
			await screen.findByRole("button", { name: "Shuffle Drama" }),
		);
		await waitFor(() =>
			expect(push).toHaveBeenCalledWith("/play/movie/41?queue=1"),
		);
		expect(get).toHaveBeenCalledWith("/watch/shuffle", {
			params: { scope: "genre", value: "Drama", mediaType: undefined },
		});
	});

	test("Play something plays a random pick", async () => {
		get.mockImplementation(async (url: string) => {
			if (url === "/watch/home") return { data: home };
			if (url === "/watch/random")
				return { data: card({ id: 31, title: "Pick" }) };
			return { data: {} };
		});
		renderWithClient(<WatchHome />);
		fireEvent.click(
			await screen.findByRole("button", { name: /Play something/ }),
		);
		await waitFor(() =>
			expect(push).toHaveBeenCalledWith("/play/movie/31"),
		);
	});

	test("shows an empty state when nothing is in the library", async () => {
		get.mockResolvedValue({ data: { rows: [] } });
		renderWithClient(<WatchHome />);
		expect(await screen.findByText(/nothing to watch yet/)).toBeTruthy();
	});
});

describe("Watch cards", () => {
	test("poster cards link to the detail page", () => {
		renderWithClient(<WatchCard card={recentMovie} variant="poster" />);
		const link = screen.getByRole("link", { name: /Night Train/ });
		expect(link.getAttribute("href")).toBe("/watch/movie/7");
		expect(link.querySelector("img")?.getAttribute("src")).toBe(
			"https://image.tmdb.org/t/p/w342/poster.jpg",
		);
	});

	test("wide episode cards play and show progress", () => {
		renderWithClient(<WatchCard card={continueEpisode} variant="wide" />);
		const link = screen.getByRole("link", { name: /Harbor Lights/ });
		expect(link.getAttribute("href")).toBe("/play/episode/55");
		expect(
			screen.getByRole("progressbar").getAttribute("aria-valuenow"),
		).toBe("25");
		expect(screen.getByText("S1E1 Pilot")).toBeTruthy();
	});

	test("wide episode cards without a still show a frame over the series backdrop", () => {
		const frameUrl = "/stream/frames/5/720.webp?v=k&t=t";
		renderWithClient(
			<WatchCard
				card={{ ...continueEpisode, stillPath: null, frameUrl }}
				variant="wide"
			/>,
		);
		const link = screen.getByRole("link", { name: /Harbor Lights/ });
		expect(
			link.querySelector("[data-frame-image]")?.getAttribute("src"),
		).toBe(frameUrl);
		expect(link.querySelector("img")?.getAttribute("src")).toBe(
			"https://image.tmdb.org/t/p/w780/backdrop.jpg",
		);
	});

	test("a still wins over the frame", () => {
		renderWithClient(
			<WatchCard
				card={{
					...continueEpisode,
					frameUrl: "/stream/frames/5/720.webp?v=k&t=t",
				}}
				variant="wide"
			/>,
		);
		const link = screen.getByRole("link", { name: /Harbor Lights/ });
		expect(link.querySelector("[data-frame-image]")).toBeNull();
	});

	test("track cards queue their row in the music player", () => {
		const tracks = [
			card({
				mediaType: "track",
				id: 1,
				title: "One",
				subtitle: "Artist",
			}),
			card({
				mediaType: "track",
				id: 2,
				title: "Two",
				subtitle: "Artist",
			}),
		];
		renderWithClient(
			<WatchCard card={tracks[1]} variant="poster" siblings={tracks} />,
		);
		fireEvent.click(screen.getByRole("button", { name: /Play Two/ }));
		expect(playQueue).toHaveBeenCalledWith(
			[
				expect.objectContaining({ id: 1 }),
				expect.objectContaining({ id: 2 }),
			],
			1,
		);
	});

	test("picks wide cards for episodes and continue rows", () => {
		expect(cardVariantFor(recentMovie)).toBe("poster");
		expect(cardVariantFor(recentMovie, "continue")).toBe("wide");
		expect(cardVariantFor(continueEpisode)).toBe("wide");
	});

	test("reads shuffle scopes from row ids", () => {
		expect(
			rowShuffleScope({ id: "genre:Science Fiction", kind: "genre" }),
		).toEqual({
			scope: "genre",
			value: "Science Fiction",
		});
		expect(
			rowShuffleScope({ id: "collection:4", kind: "collection" }),
		).toEqual({
			scope: "collection",
			value: "4",
		});
		expect(
			rowShuffleScope({ id: "recent-movies", kind: "recent" }),
		).toBeNull();
	});

	test("works out the page of every row kind", () => {
		const show = card({ mediaType: "show", id: 3 });
		const movie = card({ id: 4 });
		expect(
			rowPageHref({
				id: "genre:Sci-Fi & Fantasy",
				kind: "genre",
				items: [show, show, movie],
			}),
		).toBe("/watch/shows?genre=Sci-Fi%20%26%20Fantasy");
		expect(
			rowPageHref({
				id: "genre:Drama",
				kind: "genre",
				items: [show, movie],
			}),
		).toBe("/watch/movies?genre=Drama");
		expect(
			rowPageHref({
				id: "genre:Jazz",
				kind: "genre",
				items: [card({ mediaType: "album", id: 5 })],
			}),
		).toBe("/watch/music?genre=Jazz");
		expect(
			rowPageHref({ id: "collection:12", kind: "collection", items: [] }),
		).toBe("/watch/collections/12");
		expect(rowPageHref({ id: "later", kind: "later", items: [] })).toBe(
			"/watch/later",
		);
		expect(rowPageHref({ id: "catchup", kind: "catchup", items: [] })).toBe(
			"/watch/later",
		);
		expect(
			rowPageHref({ id: "recent-anime", kind: "recent", items: [] }),
		).toBe("/watch/shows?sort=added");
		expect(
			rowPageHref({ id: "recent-albums", kind: "recent", items: [] }),
		).toBe("/watch/music?sort=added");
		expect(
			rowPageHref({ id: "quick:short", kind: "pick", items: [] }),
		).toBe("/watch/picker?row=quick%3Ashort");
		expect(
			rowPageHref({ id: "because:anime:21", kind: "because", items: [] }),
		).toBe("/watch/anime/21");
		for (const id of ["continue", "nextup", "coming"])
			expect(rowPageHref({ id, kind: id, items: [] })).toBeNull();
	});

	test("image helper keeps absolute URLs", () => {
		expect(watchImageUrl("https://cdn-images.dzcdn.net/a.jpg")).toBe(
			"https://cdn-images.dzcdn.net/a.jpg",
		);
		expect(watchImageUrl(null)).toBeNull();
	});
});
