import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import {
	filtersFromRow,
	personHref,
	pickerParams,
	quotePlayTarget,
	type QuoteResult,
} from "@/lib/api/discovery";
import QuoteSearch from "@/components/watch/QuoteSearch";
import WatchPicker, {
	filtersFromContext,
	pickContextOf,
} from "@/components/watch/WatchPicker";
import WatchLater, {
	arrangeLater,
	laterAvailability,
	planPercent,
} from "@/components/watch/WatchLater";
import type { CatchupPlan, LaterEntry } from "@/lib/api/discovery";
import YearReview, { formatHours } from "@/components/watch/YearReview";
import { planSummary } from "@/components/watch/DiscoveryDetailExtras";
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
const push = vi.fn();
vi.mock("next/navigation", () => ({
	useRouter: () => ({ push, replace: vi.fn(), back: vi.fn() }),
	usePathname: () => "/watch",
}));
vi.mock("@/components/player/MusicPlayerContext", () => ({
	useMusicPlayer: () => ({ playQueue: vi.fn(), current: null }),
	useMusicProgress: () => ({ position: 0, duration: 0 }),
}));

const requestable = new Set<string>();
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({
		canRequest: (mediaType: string) => requestable.has(mediaType),
		isAdmin: false,
		canManage: () => false,
	}),
}));

const get = vi.mocked(api.get);
const post = vi.mocked(api.post);
const put = vi.mocked(api.put);
const del = vi.mocked(api.delete);

function card(overrides: object = {}) {
	return {
		mediaType: "movie",
		id: 7,
		title: "Night Train",
		subtitle: null,
		year: 2021,
		posterPath: null,
		backdropPath: null,
		stillPath: null,
		progress: null,
		playable: true,
		badge: null,
		...overrides,
	};
}

// Answers GET requests by path. Unknown paths answer an empty object.
function route(answers: Record<string, unknown>) {
	get.mockImplementation(async (url: string) => ({
		data: url in answers ? answers[url] : {},
	}));
}

beforeEach(() => {
	requestable.clear();
	post.mockReset();
	get.mockReset();
	put.mockReset();
	del.mockReset();
	push.mockReset();
	del.mockResolvedValue({ data: undefined });
});

describe("Discovery client helpers", () => {
	test("picker filters repeat keywords and leave out empty values", () => {
		const params = pickerParams({
			mediaType: "movie",
			maxMinutes: 90,
			genre: "Comedy",
			mood: null,
			keywords: ["heist", " ", "snow"],
			unseen: true,
			minRating: 0,
		});
		expect(params.toString()).toBe(
			"mediaType=movie&maxMinutes=90&genre=Comedy&keyword=heist&keyword=snow&unseen=true",
		);
	});

	test("a quick pick row id replaces the other filters", () => {
		expect(
			pickerParams({ row: "quick:short", genre: "Drama" }).toString(),
		).toBe("row=quick%3Ashort");
		expect(filtersFromRow("quick:short")).toEqual({
			mediaType: "movie",
			maxMinutes: 90,
			unseen: true,
		});
		expect(filtersFromRow("quick:unseen:Science Fiction")).toEqual({
			genre: "Science Fiction",
			unseen: true,
		});
		expect(filtersFromRow(null)).toEqual({});
	});

	test("person links use AniList for anime and TMDB otherwise", () => {
		expect(personHref("movie", 12)).toBe("/watch/people/tmdb/12");
		expect(personHref("anime", 5)).toBe("/watch/people/anilist/5");
		expect(personHref("show", null)).toBeNull();
	});

	test("a quote plays from its whole second", () => {
		const result = {
			card: card({ mediaType: "episode", id: 5 }),
			position: 61.8,
		} as unknown as QuoteResult;
		expect(quotePlayTarget(result)).toEqual({
			mediaType: "episode",
			id: 5,
			startSeconds: 61,
		});
	});

	test("hours and plan summaries read plainly", () => {
		expect(formatHours(0.5)).toBe("30 minutes");
		expect(formatHours(1)).toBe("1 hour");
		expect(formatHours(12.5)).toBe("12.5 hours");
		expect(
			planSummary({
				done: false,
				episodesLeft: 9,
				daysLeft: 3,
				perDay: 3,
			} as never),
		).toBe("9 episodes left, about 3 episodes a day.");
	});
});

describe("Quote search", () => {
	test("lists matching lines with a play link at the moment", async () => {
		route({
			"/watch/quotes": {
				query: "be back",
				exact: true,
				results: [
					{
						card: card({
							mediaType: "episode",
							id: 5,
							title: "Pilot",
							subtitle: "S1E1 Pilot",
							show: { type: "show", id: 3, title: "Night Shift" },
						}),
						text: "I'll be back",
						before: "Where are you going?",
						after: "Promise?",
						language: "en",
						startSeconds: 64,
						endSeconds: 66,
						position: 62,
						time: "1:04",
					},
				],
			},
		});
		renderWithClient(<QuoteSearch initialQuery="be back" />);
		const list = await screen.findByRole("list", {
			name: "Matching lines",
		});
		const line = list.querySelector("[data-quote-line]");
		expect(line?.textContent).toContain("I'll be back");
		expect(
			[...(line?.querySelectorAll("mark") ?? [])].map(
				(mark) => mark.textContent,
			),
		).toEqual(["be", "back"]);
		expect(within(list).getByText("Where are you going?")).toBeTruthy();
		expect(within(list).getByText("Promise?")).toBeTruthy();
		const play = within(list).getByRole("link", {
			name: "Play Night Shift at 1:04",
		});
		expect(play.getAttribute("href")).toBe("/play/episode/5?t=62");
		expect(get).toHaveBeenCalledWith("/watch/quotes", {
			params: { q: "be back" },
		});
	});

	test("says when only lines with every word matched", async () => {
		route({
			"/watch/quotes": {
				query: "back be",
				exact: false,
				results: [
					{
						card: card(),
						text: "Be right back",
						language: "en",
						startSeconds: 10,
						endSeconds: 11,
						position: 8,
						time: "0:10",
					},
				],
			},
		});
		renderWithClient(<QuoteSearch initialQuery="back be" />);
		expect(
			await screen.findByText(/No line has these words in this order/),
		).toBeTruthy();
	});
});

describe("Quote search states", () => {
	beforeEach(() => window.localStorage.clear());

	test("starts as a hero with this profile's recent searches", async () => {
		route({ "/profiles/active": { id: 4 } });
		window.localStorage.setItem(
			"kinora.quoteSearches.4",
			JSON.stringify(["be back", "open the door"]),
		);
		renderWithClient(<QuoteSearch />);
		expect(
			screen.getByRole("heading", { name: "Find a line" }),
		).toBeTruthy();
		fireEvent.click(
			await screen.findByRole("button", { name: "open the door" }),
		);
		expect((screen.getByRole("searchbox") as HTMLInputElement).value).toBe(
			"open the door",
		);
	});

	test("remembers a search that found lines", async () => {
		route({
			"/profiles/active": { id: 4 },
			"/watch/quotes": {
				query: "be back",
				exact: true,
				results: [
					{
						card: card(),
						text: "Be back soon",
						language: "en",
						startSeconds: 10,
						endSeconds: 11,
						position: 8,
						time: "0:10",
					},
				],
			},
		});
		renderWithClient(<QuoteSearch initialQuery="be back" />);
		await screen.findByRole("list", { name: "Matching lines" });
		await waitFor(() =>
			expect(
				JSON.parse(
					window.localStorage.getItem("kinora.quoteSearches.4") ??
						"[]",
				),
			).toEqual(["be back"]),
		);
	});

	test("gives a tip when no line matches", async () => {
		route({
			"/watch/quotes": { query: "zzz qqq", exact: false, results: [] },
		});
		renderWithClient(<QuoteSearch initialQuery="zzz qqq" />);
		expect(await screen.findByText("No matching line")).toBeTruthy();
		expect(screen.getByText(/Try fewer words/)).toBeTruthy();
	});
});

describe("Picker", () => {
	const options = {
		types: ["movie", "show"],
		genres: ["Comedy", "Drama"],
		moods: [{ key: "light", label: "Light and fun" }],
		keywords: ["heist"],
	};

	test("starts from a quick pick row and narrows by theme", async () => {
		route({
			"/watch/picker/options": options,
			"/watch/picker": { items: [card()], more: false },
		});
		renderWithClient(
			<WatchPicker initialFilters={filtersFromRow("quick:short")} />,
		);
		expect(
			await screen.findByRole("link", { name: /Night Train/ }),
		).toBeTruthy();
		const first = get.mock.calls.find(([url]) => url === "/watch/picker");
		const firstParams = (first?.[1] as { params: URLSearchParams }).params;
		expect(firstParams.get("maxMinutes")).toBe("90");
		expect(firstParams.get("unseen")).toBe("true");
		expect(
			screen
				.getByRole("switch", { name: /not seen/ })
				.getAttribute("aria-checked"),
		).toBe("true");

		fireEvent.click(await screen.findByRole("button", { name: "heist" }));
		await waitFor(() => {
			const calls = get.mock.calls.filter(
				([url]) => url === "/watch/picker",
			);
			const last = calls[calls.length - 1][1] as {
				params: URLSearchParams;
			};
			expect(last.params.getAll("keyword")).toEqual(["heist"]);
		});
	});

	test("plays one random pick", async () => {
		route({
			"/watch/picker/options": options,
			"/watch/picker": { items: [card()], more: false },
			"/watch/picker/shuffle": { items: [card({ id: 9 })] },
		});
		renderWithClient(<WatchPicker />);
		fireEvent.click(
			await screen.findByRole("button", { name: /Play one at random/ }),
		);
		await waitFor(() => expect(push).toHaveBeenCalledWith("/play/movie/9"));
		const shuffle = get.mock.calls.find(
			([url]) => url === "/watch/picker/shuffle",
		);
		expect(
			(shuffle?.[1] as { params: URLSearchParams }).params.get("count"),
		).toBe("1");
	});

	test("reads a genre or collection context from the address", () => {
		expect(pickContextOf("genre", " Action ")).toEqual({
			scope: "genre",
			value: "Action",
		});
		expect(pickContextOf("collection", "12")).toEqual({
			scope: "collection",
			value: "12",
		});
		expect(pickContextOf("collection", "twelve")).toBeNull();
		expect(pickContextOf("artist", "4")).toBeNull();
		expect(pickContextOf("genre", "")).toBeNull();
		expect(
			filtersFromContext(
				{ scope: "genre", value: "Action" },
				"show,anime",
			),
		).toEqual({ genre: "Action", mediaType: "show,anime" });
		expect(
			filtersFromContext({ scope: "collection", value: "12" }, "album"),
		).toEqual({ collection: 12 });
	});

	test("picks within a collection and clears it from the chip", async () => {
		route({
			"/watch/picker/options": options,
			"/watch/picker": { items: [card()], more: false },
			"/watch/collections": [{ id: 12, name: "Heist Night" }],
		});
		const onClearContext = vi.fn();
		renderWithClient(
			<WatchPicker
				initialFilters={{ collection: 12 }}
				context={{ scope: "collection", value: "12" }}
				onClearContext={onClearContext}
			/>,
		);
		expect(await screen.findByText("Heist Night")).toBeTruthy();
		expect(screen.getByText(/Picking from/)).toBeTruthy();
		const first = get.mock.calls.find(([url]) => url === "/watch/picker");
		expect(
			(first?.[1] as { params: URLSearchParams }).params.get(
				"collection",
			),
		).toBe("12");

		fireEvent.click(
			screen.getByRole("button", {
				name: "Stop picking from Heist Night",
			}),
		);
		expect(onClearContext).toHaveBeenCalled();
		expect(screen.queryByText(/Picking from/)).toBeNull();
		await waitFor(() => {
			const calls = get.mock.calls.filter(
				([url]) => url === "/watch/picker",
			);
			const last = calls[calls.length - 1][1] as {
				params: URLSearchParams;
			};
			expect(last.params.get("collection")).toBeNull();
		});
	});

	test("shows a genre chip while the genre filter holds it", async () => {
		route({
			"/watch/picker/options": options,
			"/watch/picker": { items: [card()], more: false },
		});
		renderWithClient(
			<WatchPicker
				initialFilters={{ genre: "Comedy" }}
				context={{ scope: "genre", value: "Comedy" }}
			/>,
		);
		expect(await screen.findByText(/Picking from/)).toBeTruthy();
		fireEvent.click(
			screen.getByRole("button", { name: "Stop picking from Comedy" }),
		);
		expect(screen.queryByText(/Picking from/)).toBeNull();
	});
});

describe("Up Later page", () => {
	test("lists library titles, waiting titles and catch-up plans", async () => {
		route({
			"/watch/later": {
				entries: [
					{
						id: 1,
						mediaType: "movie",
						mediaId: 7,
						externalId: 70,
						title: "Night Train",
						year: 2021,
						posterPath: null,
						addedAt: null,
						card: card(),
						requestStatus: null,
					},
					{
						id: 2,
						mediaType: "show",
						mediaId: null,
						externalId: 99,
						title: "Far Shore",
						year: 2026,
						posterPath: null,
						addedAt: null,
						card: null,
						requestStatus: "pending",
					},
				],
			},
			"/watch/catchup": {
				plans: [
					{
						seriesType: "show",
						seriesId: 3,
						title: "Night Shift",
						posterPath: null,
						backdropPath: null,
						premiere: { date: "2027-03-04", season: 2, episode: 1 },
						targetDate: "2027-03-04",
						daysLeft: 4,
						episodesLeft: 8,
						missingFiles: 0,
						perDay: 2,
						dueToday: 2,
						watchedToday: 0,
						nextEpisodes: [
							{ mediaType: "episode", id: 41, code: "S1E3" },
						],
						done: false,
						planned: true,
					},
				],
			},
		});
		renderWithClient(<WatchLater />);
		expect(
			await screen.findByRole("link", { name: /Night Train/ }),
		).toBeTruthy();
		expect(screen.getByText("Far Shore")).toBeTruthy();
		expect(screen.getAllByText("Requested").length).toBeGreaterThan(0);
		expect(screen.getByText("Ready to play")).toBeTruthy();
		expect(
			screen.getByRole("button", { name: "Play Night Train" }),
		).toBeTruthy();
		expect(await screen.findByText(/2 episodes due today/)).toBeTruthy();
		expect(
			screen
				.getByRole("link", { name: "Play Night Shift S1E3" })
				.getAttribute("href"),
		).toBe("/play/episode/41");

		fireEvent.click(
			screen.getByRole("button", {
				name: "Remove Far Shore from Up Later",
			}),
		);
		await waitFor(() => expect(del).toHaveBeenCalledWith("/watch/later/2"));
		fireEvent.click(
			screen.getByRole("button", {
				name: "Remove the catch-up plan of Night Shift",
			}),
		);
		await waitFor(() =>
			expect(del).toHaveBeenCalledWith("/watch/catchup/show/3"),
		);
	});
});

function laterEntry(overrides: Partial<LaterEntry>): LaterEntry {
	return {
		id: 1,
		mediaType: "movie",
		mediaId: null,
		externalId: 10,
		title: "Title",
		year: 2020,
		posterPath: null,
		addedAt: "2026-01-01T00:00:00",
		card: null,
		requestStatus: null,
		...overrides,
	};
}

describe("Up Later actions", () => {
	test("gives titles without an action a disabled status button", async () => {
		route({
			"/watch/later": {
				entries: [
					laterEntry({
						id: 5,
						title: "Long Coast",
						requestStatus: "pending",
					}),
					laterEntry({
						id: 6,
						title: "Blue Lantern",
						requestStatus: "approved",
					}),
				],
			},
			"/watch/catchup": { plans: [] },
		});
		renderWithClient(<WatchLater />);
		const requested = await screen.findByRole("button", {
			name: "Requested",
		});
		expect((requested as HTMLButtonElement).disabled).toBe(true);
		const soon = screen.getByRole("button", { name: "Downloading soon" });
		expect((soon as HTMLButtonElement).disabled).toBe(true);
	});
});

describe("Up Later arrangement", () => {
	const ready = laterEntry({
		id: 1,
		title: "Bravo",
		year: 2019,
		mediaId: 7,
		addedAt: "2026-03-01T00:00:00",
		card: card({ id: 7, title: "Bravo", year: 2019 }) as LaterEntry["card"],
	});
	const coming = laterEntry({
		id: 2,
		mediaType: "show",
		title: "Alpha",
		year: 2024,
		mediaId: 9,
		addedAt: "2026-02-01T00:00:00",
		card: card({
			mediaType: "show",
			id: 9,
			title: "Alpha",
			year: 2024,
			playable: false,
		}) as LaterEntry["card"],
	});
	const outside = laterEntry({
		id: 3,
		title: "Charlie",
		year: null,
		addedAt: "2026-04-01T00:00:00",
	});
	const all = [ready, coming, outside];

	test("tells ready, coming and outside titles apart", () => {
		expect(all.map(laterAvailability)).toEqual([
			"ready",
			"coming",
			"notInLibrary",
		]);
	});

	test("sorts by saved time, title and release year", () => {
		const titles = (sort: Parameters<typeof arrangeLater>[1]) =>
			arrangeLater(all, sort, "all", "all").map((entry) => entry.title);
		expect(titles("saved")).toEqual(["Charlie", "Bravo", "Alpha"]);
		expect(titles("savedOldest")).toEqual(["Alpha", "Bravo", "Charlie"]);
		expect(titles("title")).toEqual(["Alpha", "Bravo", "Charlie"]);
		expect(titles("releaseNewest")).toEqual(["Alpha", "Bravo", "Charlie"]);
		expect(titles("releaseOldest")).toEqual(["Bravo", "Alpha", "Charlie"]);
	});

	test("filters by type and availability", () => {
		expect(
			arrangeLater(all, "saved", "show", "all").map((entry) => entry.id),
		).toEqual([2]);
		expect(
			arrangeLater(all, "saved", "all", "notInLibrary").map(
				(entry) => entry.id,
			),
		).toEqual([3]);
		expect(arrangeLater(all, "saved", "show", "ready")).toEqual([]);
	});

	test("works out the share of a plan watched", () => {
		const plan = {
			episodesLeft: 6,
			episodesAired: 24,
			done: false,
		} as CatchupPlan;
		expect(planPercent(plan)).toBe(75);
		expect(planPercent({ ...plan, episodesAired: undefined })).toBeNull();
		expect(planPercent({ ...plan, done: true })).toBe(100);
	});
});

describe("Up Later states", () => {
	test("shows one designed state with links when nothing is saved", async () => {
		route({
			"/watch/later": { entries: [] },
			"/watch/catchup": { plans: [] },
		});
		renderWithClient(<WatchLater />);
		expect(await screen.findByText("Nothing saved yet")).toBeTruthy();
		expect(
			screen.getByRole("link", { name: "Browse" }).getAttribute("href"),
		).toBe("/watch");
		expect(
			screen.getByRole("link", { name: "Search" }).getAttribute("href"),
		).toBe("/watch/search");
		expect(screen.getByText(/A show with a new season/)).toBeTruthy();
	});

	test("collapses an empty section next to one with titles", async () => {
		route({
			"/watch/later": {
				entries: [
					laterEntry({ id: 5, title: "Far Shore", externalId: 99 }),
				],
			},
			"/watch/catchup": { plans: [] },
		});
		requestable.add("movie");
		post.mockResolvedValue({ data: { status: "pending" } });
		renderWithClient(<WatchLater />);
		expect(await screen.findByText("Far Shore")).toBeTruthy();
		expect(screen.getByText("No plans yet")).toBeTruthy();
		expect(screen.getByText("Not requested")).toBeTruthy();
		fireEvent.click(
			screen.getByRole("button", { name: "Request Far Shore" }),
		);
		await waitFor(() =>
			expect(post).toHaveBeenCalledWith(
				"/requests",
				expect.objectContaining({ externalId: 99, mediaType: "movie" }),
			),
		);
	});

	test("draws plan progress, pace and the next episode", async () => {
		route({
			"/watch/later": { entries: [] },
			"/watch/catchup": {
				plans: [
					{
						seriesType: "show",
						seriesId: 3,
						title: "Night Shift",
						posterPath: null,
						backdropPath: null,
						premiere: null,
						targetDate: "2027-03-04",
						daysLeft: 4,
						episodesLeft: 8,
						episodesAired: 32,
						missingFiles: 1,
						perDay: 2,
						dueToday: 0,
						watchedToday: 0,
						nextEpisodes: [
							{
								mediaType: "episode",
								id: 41,
								code: "S1E3",
								title: "Open Water",
							},
						],
						done: false,
						planned: true,
					},
				],
			},
		});
		renderWithClient(<WatchLater />);
		expect(
			await screen.findByText("24 of 32 episodes watched"),
		).toBeTruthy();
		expect(screen.getByText("75%")).toBeTruthy();
		expect(screen.getByText("2 a day")).toBeTruthy();
		expect(screen.getByText("On track")).toBeTruthy();
		expect(screen.getByText("S1E3 · Open Water")).toBeTruthy();
		expect(
			screen.getByText(/1 of the episodes left have no file yet/),
		).toBeTruthy();
		expect(screen.getByText("Nothing saved yet")).toBeTruthy();
	});
});

describe("Year in review", () => {
	const summary = {
		year: 2026,
		hoursWatched: 120.5,
		hoursListened: 30,
		moviesFinished: 14,
		episodesFinished: 80,
		songsPlayed: 300,
		topShows: [
			{
				mediaType: "show",
				id: 3,
				title: "Night Shift",
				posterPath: null,
				hours: 40,
				episodes: 30,
			},
		],
		topMovies: [],
		topGenres: [{ name: "Drama", hours: 60, share: 0.5 }],
		topSongs: [
			{
				id: 1,
				title: "Open Road",
				artist: "The Lanes",
				albumId: 2,
				coverUrl: null,
				plays: 25,
			},
		],
		topArtists: [{ name: "The Lanes", plays: 40 }],
		months: [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12],
		busiestMonth: 12,
		empty: false,
		profileId: 4,
		profileName: "Sam",
		shared: false,
		final: false,
		years: [2026, 2025],
	};

	test("shows the year's totals and tops, private until shared", async () => {
		route({ "/watch/review": summary });
		put.mockResolvedValue({ data: { ...summary, shared: true } });
		renderWithClient(<YearReview />);
		expect(await screen.findByText("120.5 hours")).toBeTruthy();
		expect(screen.getByRole("link", { name: "Night Shift" })).toBeTruthy();
		expect(screen.getByText("Open Road")).toBeTruthy();
		expect(screen.getByText("December")).toBeTruthy();
		expect(screen.getByText(/Only this profile can see/)).toBeTruthy();

		fireEvent.click(screen.getByRole("switch", { name: /Share/ }));
		await waitFor(() =>
			expect(put).toHaveBeenCalledWith("/watch/review/2026/share", {
				shared: true,
			}),
		);
		expect(
			await screen.findByRole("button", { name: /Copy link/ }),
		).toBeTruthy();
	});

	test("says when nothing was played", async () => {
		route({ "/watch/review": { ...summary, empty: true } });
		renderWithClient(<YearReview />);
		expect(
			await screen.findByText(
				"Nothing was played in 2026 on this profile.",
			),
		).toBeTruthy();
		expect(screen.getByText("Nothing played in 2026 yet")).toBeTruthy();
		expect(screen.getByRole("link", { name: "Browse" })).toBeTruthy();
		expect(screen.getByRole("switch", { name: /Share/ })).toBeTruthy();
	});

	test("charts the time of day by hour and by weekday", async () => {
		const byHour = Array.from({ length: 24 }, (_value, hour) =>
			hour === 21 ? 30 : hour === 20 ? 12 : 0,
		);
		route({
			"/watch/review": {
				...summary,
				hoursByHour: byHour,
				hoursByWeekday: [1, 2, 3, 4, 20, 9, 5],
			},
		});
		renderWithClient(<YearReview />);
		expect(await screen.findByText("Time of day")).toBeTruthy();
		expect(screen.getByText("Most watched around 9 PM")).toBeTruthy();
		fireEvent.click(screen.getByRole("button", { name: "By day" }));
		expect(screen.getByText("Most watched on Fridays")).toBeTruthy();
		expect(
			screen
				.getByRole("button", { name: "By day" })
				.getAttribute("aria-pressed"),
		).toBe("true");
	});

	test("leaves the time of day out of summaries stored without it", async () => {
		route({ "/watch/review": summary });
		renderWithClient(<YearReview />);
		expect(await screen.findByText("Hours by month")).toBeTruthy();
		expect(screen.queryByText("Time of day")).toBeNull();
	});

	test("asks for more plays when the year has little in it", async () => {
		route({
			"/watch/review": { ...summary, topShows: [], topMovies: [] },
		});
		renderWithClient(<YearReview />);
		expect(
			await screen.findByText("The year is just getting started"),
		).toBeTruthy();
		expect(screen.getByText("Top genres")).toBeTruthy();
		expect(screen.getByText("Hours by month")).toBeTruthy();
	});
});
