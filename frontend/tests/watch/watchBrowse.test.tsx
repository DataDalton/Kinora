import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import WatchBrowse, { BROWSE_LINK } from "@/components/watch/WatchBrowse";
import WatchMusic from "@/components/watch/WatchMusic";
import WatchPlaylist from "@/components/watch/WatchPlaylist";
import WatchTopBar from "@/components/watch/WatchTopBar";
import { getBrowsePage, EMPTY_FILTERS } from "@/lib/api/watchBrowse";
import { normalizeProfile } from "@/lib/api/watch";
import { renderWithClient } from "../renderWithClient";
import { Film } from "lucide-react";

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

const push = vi.fn();
let searchParams = new URLSearchParams();
vi.mock("next/navigation", () => ({
	useRouter: () => ({ push, replace: vi.fn(), back: vi.fn() }),
	usePathname: () => "/watch/music",
	useSearchParams: () => searchParams,
}));

const playQueue = vi.fn();
vi.mock("@/components/player/MusicPlayerContext", () => ({
	useMusicPlayer: () => ({ playQueue, current: null }),
	useMusicProgress: () => ({ position: 0, duration: 0 }),
}));

// The permissions the signed in user holds, set per test.
const granted = new Set<string>();
vi.mock("@/contexts/PermissionContext", () => ({
	useOptionalPermissions: () => ({
		hasPermission: (permission: string) => granted.has(permission),
	}),
	usePermissions: () => ({
		hasPermission: (permission: string) => granted.has(permission),
	}),
}));

const get = vi.mocked(api.get);

function card(id: number, title: string, mediaType = "movie") {
	return {
		mediaType,
		id,
		title,
		subtitle: null,
		year: 2001,
		posterPath: null,
		backdropPath: null,
		playable: true,
	};
}

// Answers each URL, and records the query of every browse page request.
const pageRequests: URLSearchParams[] = [];
function route(answers: Record<string, unknown>) {
	get.mockImplementation(
		async (url: string, config?: { params?: unknown }) => {
			if (
				config?.params instanceof URLSearchParams &&
				url.startsWith("/watch/browse/") &&
				!url.endsWith("/options")
			)
				pageRequests.push(config.params);
			if (url === "/profiles/active")
				return { data: { id: 5, name: "Sam" } };
			return { data: url in answers ? answers[url] : {} };
		},
	);
}

beforeEach(() => {
	get.mockReset();
	push.mockReset();
	playQueue.mockReset();
	pageRequests.length = 0;
	localStorage.clear();
	searchParams = new URLSearchParams();
	granted.clear();
});

describe("browse requests", () => {
	test("send each genre as its own key and leave unset filters out", async () => {
		route({ "/watch/browse/movies": { items: [], more: false, total: 0 } });
		await getBrowsePage(
			"movies",
			"title",
			{
				...EMPTY_FILTERS,
				genres: ["Drama", "Crime"],
				picture: "hdr",
				minRating: 7,
			},
			60,
		);
		const params = pageRequests[0];
		expect(params.getAll("genre")).toEqual(["Drama", "Crime"]);
		expect(params.get("sort")).toBe("title");
		expect(params.get("picture")).toBe("hdr");
		expect(params.get("minRating")).toBe("7");
		expect(params.get("offset")).toBe("60");
		expect(params.has("watch")).toBe(false);
		expect(params.has("decade")).toBe(false);
		expect(params.has("artist")).toBe(false);
	});

	test("send only the filters the section offers", async () => {
		route({
			"/watch/browse/movies": { items: [], more: false, total: 0 },
			"/watch/browse/shows": { items: [], more: false, total: 0 },
			"/watch/browse/albums": { items: [], more: false, total: 0 },
		});
		const filters = {
			...EMPTY_FILTERS,
			decade: 1990,
			runtime: "long" as const,
			status: "ended" as const,
			kind: "anime" as const,
			watch: "inProgress" as const,
		};
		await getBrowsePage("movies", "added", filters, 0);
		await getBrowsePage("shows", "added", filters, 0);
		await getBrowsePage("albums", "added", filters, 0);
		const [movies, shows, albums] = pageRequests;
		expect(movies.get("runtime")).toBe("long");
		expect(movies.get("watch")).toBe("inProgress");
		expect(movies.has("decade")).toBe(false);
		expect(movies.has("status")).toBe(false);
		expect(shows.get("status")).toBe("ended");
		expect(shows.get("kind")).toBe("anime");
		expect(shows.has("runtime")).toBe(false);
		expect(albums.get("decade")).toBe("1990");
		expect(albums.has("watch")).toBe(false);
	});
});

describe("Movies page", () => {
	const renderMovies = () =>
		renderWithClient(
			<WatchBrowse
				section="movies"
				title="Movies"
				icon={Film}
				noun={{ singular: "movie", plural: "movies" }}
				shuffleTypes="movie"
			/>,
		);

	test("filters by genre and counts the movies only while narrowed", async () => {
		route({
			"/watch/browse/movies": {
				items: [card(1, "Night Train"), card(2, "Harbor")],
				more: false,
				total: 2,
			},
			"/watch/browse/movies/options": {
				genres: [
					{ name: "Drama", count: 2 },
					{ name: "Crime", count: 1 },
				],
				decades: [1990, 2000],
			},
		});
		renderMovies();
		expect(await screen.findByText("Night Train")).toBeTruthy();
		// The banner states the total, so the filter row has no count until a filter is set.
		expect(screen.queryByText("2 movies")).toBeNull();

		fireEvent.click(screen.getByRole("button", { name: "Genres" }));
		fireEvent.click(await screen.findByRole("button", { name: /Crime/ }));
		await waitFor(() =>
			expect(pageRequests.at(-1)?.getAll("genre")).toEqual(["Crime"]),
		);
		expect(await screen.findByText("2 movies")).toBeTruthy();
		expect(
			JSON.parse(
				localStorage.getItem("kinora.watch.browse.5.movies") ?? "{}",
			).genres,
		).toEqual(["Crime"]);
		fireEvent.click(screen.getByRole("button", { name: /Clear filters/ }));
		expect(
			JSON.parse(
				localStorage.getItem("kinora.watch.browse.5.movies") ?? "{}",
			).genres,
		).toEqual([]);
		expect(
			screen
				.getByRole("button", { name: /Crime/ })
				.getAttribute("aria-pressed"),
		).toBe("false");
	});

	test("starts with the profile's saved sort and filters", async () => {
		localStorage.setItem(
			"kinora.watch.browse.5.movies",
			JSON.stringify({ sort: "title", watch: "unwatched", decade: 1990 }),
		);
		route({
			"/watch/browse/movies": { items: [], more: false, total: 0 },
			"/watch/browse/movies/options": { genres: [], decades: [1990] },
		});
		renderMovies();
		await waitFor(() =>
			expect(
				pageRequests.some(
					(params) =>
						params.get("sort") === "title" &&
						params.get("watch") === "unwatched",
				),
			).toBe(true),
		);
		// Movies have no decade filter, so a stored decade is never sent.
		expect(pageRequests.some((params) => params.has("decade"))).toBe(false);
		expect(
			await screen.findByText("No movies match these filters"),
		).toBeTruthy();
	});

	test("the banner shows the total and the filter row shuffles the section", async () => {
		route({
			"/watch/browse/movies": { items: [], more: false, total: 0 },
			"/watch/browse/movies/options": { genres: [], decades: [] },
			"/watch/browse/movies/summary": {
				stats: {
					total: 142,
					unwatched: 38,
					inProgress: 0,
					continuing: 0,
				},
				images: ["/one.jpg", "/two.jpg"],
			},
			"/watch/shuffle": [],
		});
		const { container } = renderMovies();
		expect(
			await screen.findByText(
				(_, element) =>
					element?.tagName === "P" &&
					element.textContent === "142 movies",
			),
		).toBeTruthy();
		expect(screen.getByRole("heading", { name: "Movies" })).toBeTruthy();
		expect(
			container.querySelector(
				'img[src="https://image.tmdb.org/t/p/w780/one.jpg"]',
			),
		).toBeTruthy();
		fireEvent.click(screen.getByRole("button", { name: "Shuffle movies" }));
		await waitFor(() =>
			expect(get).toHaveBeenCalledWith("/watch/shuffle", {
				params: {
					scope: "library",
					value: undefined,
					mediaType: "movie",
				},
			}),
		);
		expect(
			await screen.findByText("Nothing here can play yet."),
		).toBeTruthy();
	});

	test("the picture, watch state and age menus filter the grid", async () => {
		route({
			"/watch/browse/movies": { items: [], more: false, total: 0 },
			"/watch/browse/movies/options": {
				genres: [],
				decades: [],
				ageRatings: [{ age: 13, label: "PG-13", count: 4 }],
			},
		});
		renderMovies();
		expect(screen.queryByRole("button", { name: "Decade" })).toBeNull();
		fireEvent.click(await screen.findByRole("button", { name: "Picture" }));
		fireEvent.click(
			await screen.findByRole("option", { name: "Dolby Vision" }),
		);
		await waitFor(() =>
			expect(pageRequests.at(-1)?.get("picture")).toBe("dv"),
		);
		fireEvent.click(screen.getByRole("button", { name: "Watch state" }));
		fireEvent.click(
			await screen.findByRole("option", { name: "In progress" }),
		);
		await waitFor(() =>
			expect(pageRequests.at(-1)?.get("watch")).toBe("inProgress"),
		);
		fireEvent.click(screen.getByRole("button", { name: "Age rating" }));
		fireEvent.click(
			await screen.findByRole("option", { name: "PG-13 and under" }),
		);
		await waitFor(() =>
			expect(pageRequests.at(-1)?.get("maxAge")).toBe("13"),
		);
		expect(
			JSON.parse(
				localStorage.getItem("kinora.watch.browse.5.movies") ?? "{}",
			),
		).toMatchObject({ picture: "dv", watch: "inProgress", maxAge: 13 });
	});

	test("the shows page counts series and filters by status and type", async () => {
		route({
			"/watch/browse/shows": { items: [], more: false, total: 0 },
			"/watch/browse/shows/options": { genres: [], decades: [] },
			"/watch/browse/shows/summary": {
				stats: { total: 38, shows: 26, anime: 12, continuing: 5 },
				images: [],
			},
		});
		renderWithClient(
			<WatchBrowse
				section="shows"
				title="Shows"
				icon={Film}
				noun={{ singular: "show", plural: "shows" }}
				shuffleTypes="show,anime"
			/>,
		);
		expect(
			await screen.findByText(
				(_, element) =>
					element?.tagName === "P" &&
					element.textContent === "38 shows",
			),
		).toBeTruthy();
		expect(screen.queryByRole("button", { name: "Runtime" })).toBeNull();
		fireEvent.click(screen.getByRole("button", { name: "Status" }));
		fireEvent.click(
			await screen.findByRole("option", { name: "Still airing" }),
		);
		fireEvent.click(screen.getByRole("button", { name: "Type" }));
		fireEvent.click(await screen.findByRole("option", { name: "Anime" }));
		await waitFor(() => {
			expect(pageRequests.at(-1)?.get("status")).toBe("continuing");
			expect(pageRequests.at(-1)?.get("kind")).toBe("anime");
		});
	});

	test("a keyword address filters by that keyword until it is cleared", async () => {
		window.history.replaceState(null, "", "/watch/movies?keyword=heist");
		route({
			"/watch/browse/movies": {
				items: [card(1, "Night Train")],
				more: false,
				total: 1,
			},
			"/watch/browse/movies/options": { genres: [], decades: [] },
		});
		renderMovies();
		expect(await screen.findByText("Tagged heist")).toBeTruthy();
		await waitFor(() =>
			expect(pageRequests.at(-1)?.get("keyword")).toBe("heist"),
		);
		expect(
			pageRequests.every((params) => params.get("keyword") === "heist"),
		).toBe(true);
		fireEvent.click(screen.getByRole("button", { name: "Every movie" }));
		await waitFor(() =>
			expect(pageRequests.at(-1)?.has("keyword")).toBe(false),
		);
		expect(window.location.search).toBe("");
	});

	test("a genre address shows that genre alone and offers the picker", async () => {
		localStorage.setItem(
			"kinora.watch.browse.5.movies",
			JSON.stringify({ sort: "title", unwatched: true }),
		);
		window.history.replaceState(null, "", "/watch/movies?genre=Crime");
		route({
			"/watch/browse/movies": { items: [], more: false, total: 0 },
			"/watch/browse/movies/options": { genres: [], decades: [] },
		});
		renderMovies();
		await waitFor(() =>
			expect(
				pageRequests.some(
					(params) =>
						params.getAll("genre").join() === "Crime" &&
						params.get("sort") === "title" &&
						!params.has("unwatched"),
				),
			).toBe(true),
		);
		expect(window.location.search).toBe("");
		expect(
			screen
				.getByRole("link", { name: "Pick something from Crime" })
				.getAttribute("href"),
		).toBe("/watch/picker?scope=genre&value=Crime&mediaType=movie");
	});

	test("reads the genre and sort of a browse address", () => {
		expect(
			BROWSE_LINK.read(new URLSearchParams("sort=added&genre=Drama")),
		).toEqual({ ...EMPTY_FILTERS, genres: ["Drama"], sort: "added" });
		expect(
			BROWSE_LINK.read(new URLSearchParams("sort=sideways")),
		).toBeNull();
	});
});

describe("Music page", () => {
	test("an artist opens the albums tab filtered to that artist", async () => {
		searchParams = new URLSearchParams("tab=artists");
		route({
			"/watch/browse/artists": {
				items: [
					{ id: 9, name: "The Tides", imageUrl: null, albumCount: 3 },
				],
				more: false,
				total: 1,
			},
			"/watch/browse/albums/options": { genres: [], decades: [] },
		});
		renderWithClient(<WatchMusic />);
		fireEvent.click(
			await screen.findByRole("button", { name: "The Tides, 3 albums" }),
		);
		expect(push).toHaveBeenCalledWith("/watch/music?artist=9");
	});

	test("the albums tab names the artist it is filtered to", async () => {
		searchParams = new URLSearchParams("artist=9");
		route({
			"/watch/browse/albums": {
				items: [card(4, "Low Water", "album")],
				more: false,
				total: 1,
				artistName: "The Tides",
			},
			"/watch/browse/albums/options": { genres: [], decades: [] },
		});
		renderWithClient(<WatchMusic />);
		expect(await screen.findByText("Albums by The Tides")).toBeTruthy();
		expect(pageRequests[0].get("artist")).toBe("9");
		fireEvent.click(screen.getByRole("button", { name: /Every artist/ }));
		expect(push).toHaveBeenCalledWith("/watch/music");
	});

	test("the playlists tab lists own and shared playlists", async () => {
		searchParams = new URLSearchParams("tab=playlists");
		const summary = {
			description: null,
			kind: "manual",
			visibility: "private",
			rules: null,
			sort: null,
			limit: null,
			owner: { userId: 1, username: "sam", profileName: null },
			isOwner: true,
			canEdit: true,
			sharedWith: null,
			coverUrls: [],
			createdAt: null,
			updatedAt: null,
		};
		route({
			"/music/playlists": {
				own: [
					{
						...summary,
						id: 1,
						name: "Road trip",
						trackCount: 12,
						durationSeconds: 0,
					},
				],
				shared: [
					{
						...summary,
						id: 2,
						name: "Office",
						trackCount: 1,
						durationSeconds: 0,
						isOwner: false,
					},
				],
			},
		});
		renderWithClient(<WatchMusic />);
		expect(await screen.findByText("Road trip")).toBeTruthy();
		expect(screen.getByText("12 songs")).toBeTruthy();
		expect(screen.getByText("Shared with you")).toBeTruthy();
		expect(
			screen.getByRole("link", { name: /Office/ }).getAttribute("href"),
		).toBe("/watch/playlists/2");
	});
});

describe("Playlist page", () => {
	test("plays the playlist from the chosen song and skips songs without a file", async () => {
		const track = (id: number, title: string, hasFile = true) => ({
			id,
			title,
			durationSeconds: 200,
			trackPosition: null,
			discNumber: null,
			explicit: false,
			artistName: "The Tides",
			artistId: 9,
			albumId: 4,
			albumTitle: "Low Water",
			coverUrl: null,
			coverXlUrl: null,
			year: null,
			hasFile,
			liked: false,
			rating: null,
			playCount: 0,
			lastPlayedAt: null,
			analysis: null,
			gain: null,
		});
		route({
			"/music/playlists/1": {
				id: 1,
				name: "Road trip",
				description: null,
				kind: "smart",
				visibility: "private",
				owner: { userId: 1, username: "sam", profileName: null },
				isOwner: true,
				canEdit: true,
				trackCount: 3,
				durationSeconds: 600,
				coverUrls: [],
				tracks: [
					track(1, "Shore"),
					track(2, "Missing", false),
					track(3, "Pier"),
				],
			},
		});
		renderWithClient(<WatchPlaylist id={1} />);
		fireEvent.click(
			await screen.findByRole("button", { name: "Play Pier" }),
		);
		const [queue, index] = playQueue.mock.calls[0];
		expect(queue.map((entry: { id: number }) => entry.id)).toEqual([1, 3]);
		expect(index).toBe(1);
		expect(
			(
				screen.getByRole("button", {
					name: "Play Missing",
				}) as HTMLButtonElement
			).disabled,
		).toBe(true);
	});
});

describe("Watch top bar", () => {
	test("lists only the libraries the account may view", () => {
		granted.add("movies.view");
		granted.add("anime.view");
		renderWithClient(
			<WatchTopBar
				pathname="/watch/movies"
				profile={normalizeProfile({ id: 1, name: "Sam" })}
			/>,
		);
		const nav = screen.getByRole("navigation", { name: "Watch" });
		const labels = Array.from(nav.querySelectorAll("a")).map((link) =>
			link.getAttribute("aria-label"),
		);
		expect(labels).toEqual([
			"Home",
			"Movies",
			"Shows",
			"Collections",
			"Search",
		]);
		expect(
			screen
				.getByRole("link", { name: "Movies" })
				.getAttribute("aria-current"),
		).toBe("page");
	});
});
