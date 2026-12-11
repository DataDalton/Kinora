import type { ComponentType } from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import MoviesPage from "@/app/movies/page";
import ShowsPage from "@/app/shows/page";
import AnimePage from "@/app/anime/page";
import MusicPage from "@/app/music/page";
import GenreChips from "@/components/GenreChips";
import {
	MAX_THEME_CHIPS,
	REPEATED_PARAMS,
	genreListHref,
	genreNames,
	genresFromSearch,
	searchWithGenres,
	themeNames,
} from "@/lib/genres";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => {
	const client = { get: vi.fn(), post: vi.fn() };
	return { default: client, api: client };
});
vi.mock("next/image", () => ({
	default: ({ alt }: { alt: string }) => <span>{alt}</span>,
}));
vi.mock("@/components/LibraryImportModal", () => ({ default: () => null }));
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({
		isAdmin: true,
		hasPermission: () => true,
		canManage: () => true,
	}),
}));
vi.mock("@/components/BulkSelectionToolbar", () => ({ default: () => null }));

const get = vi.mocked(api.get);

const LIBRARY_GENRES = [
	{ name: "Action", count: 4 },
	{ name: "Drama", count: 1 },
	{ name: "Science Fiction", count: 2 },
];

function row(id: number, title: string) {
	return {
		id,
		title,
		name: title,
		original_title: title,
		overview: "",
		poster_path: null,
		release_date: "2020-01-01",
		first_air_date: "2020-01-01",
		rating: 7,
		status: "wanted",
		monitored: true,
		has_file: false,
		tags: [],
		season_count: 1,
		nb_album: 1,
		artist_name: "Artist",
		album_title: "Album",
		duration: 60,
	};
}

beforeEach(() => {
	get.mockReset();
	window.history.replaceState(null, "", "/");
	get.mockImplementation(async (url: string) => {
		if (url.endsWith("/genres"))
			return { data: { genres: LIBRARY_GENRES } };
		const rows = [row(1, "Listed title")];
		return {
			data: {
				movies: rows,
				shows: rows,
				anime: rows,
				artists: rows,
				albums: rows,
				tracks: rows,
				total: 1,
			},
		};
	});
});

afterEach(() => {
	window.history.replaceState(null, "", "/");
});

// The list requests made to one endpoint, oldest first.
function listCalls(url: string) {
	return get.mock.calls.filter((call) => call[0] === url);
}

function lastListConfig(url: string): any {
	return listCalls(url).at(-1)?.[1] ?? {};
}

async function chooseGenre(name: string) {
	const button = await screen.findByRole("button", {
		name: "Filter by genre",
	});
	await waitFor(() => expect(button.hasAttribute("disabled")).toBe(false));
	fireEvent.click(button);
	fireEvent.click(
		await screen.findByRole("option", { name: new RegExp(name) }),
	);
}

describe("genre helpers", () => {
	test("read plain names and name objects, without repeats", () => {
		expect(genreNames(["Action", "Drama", "Action"])).toEqual([
			"Action",
			"Drama",
		]);
		expect(
			genreNames([{ id: 1, name: "Pop" }, { name: " Rock " }]),
		).toEqual(["Pop", "Rock"]);
		expect(genreNames('["Horror"]')).toEqual(["Horror"]);
		expect(genreNames("not json")).toEqual([]);
		expect(genreNames(null)).toEqual([]);
		expect(genreNames([null, { name: null }, ""])).toEqual([]);
	});

	test("cap the theme chips", () => {
		const keywords = Array.from(
			{ length: 20 },
			(_, index) => `theme ${index}`,
		);
		expect(themeNames(keywords)).toHaveLength(MAX_THEME_CHIPS);
		expect(themeNames(null)).toEqual([]);
		expect(themeNames("heist")).toEqual([]);
	});

	test("link to the list filtered by a genre", () => {
		expect(genreListHref("movies", "Science Fiction")).toBe(
			"/movies?genre=Science+Fiction",
		);
		expect(genreListHref("music", "Pop", "albums")).toBe(
			"/music?view=albums&genre=Pop",
		);
		expect(genreListHref("music", "Pop")).toBe("/music?genre=Pop");
	});

	test("read and write the genre parameters of an address", () => {
		expect(genresFromSearch("?genre=Action&genre=Drama&page=2")).toEqual([
			"Action",
			"Drama",
		]);
		expect(
			searchWithGenres("?view=albums&genre=Pop", ["Rock", "Jazz"]),
		).toBe("?view=albums&genre=Rock&genre=Jazz");
		expect(searchWithGenres("?genre=Pop", [])).toBe("");
	});

	test("send repeated parameters without brackets", () => {
		expect(REPEATED_PARAMS).toEqual({ indexes: null });
	});
});

describe("GenreChips", () => {
	test("links each genre to its filtered list and shows themes below", () => {
		render(
			<GenreChips
				library="shows"
				genres={[{ id: 18, name: "Drama" }, "Crime"]}
				keywords={["drug dealer", "new mexico"]}
			/>,
		);
		expect(
			screen.getByRole("link", { name: "Drama" }).getAttribute("href"),
		).toBe("/shows?genre=Drama");
		expect(
			screen.getByRole("link", { name: "Crime" }).getAttribute("href"),
		).toBe("/shows?genre=Crime");
		const themes = screen.getByLabelText("Themes");
		expect(themes.textContent).toContain("drug dealer");
		expect(themes.textContent).toContain("new mexico");
	});

	test("shows at most the theme limit and nothing without data", () => {
		const keywords = Array.from({ length: 15 }, (_, index) => `kw${index}`);
		const { container, unmount } = render(
			<GenreChips library="anime" genres={[]} keywords={keywords} />,
		);
		expect(screen.getByLabelText("Themes").children).toHaveLength(
			MAX_THEME_CHIPS,
		);
		unmount();
		const empty = render(
			<GenreChips library="movies" genres={null} keywords={null} />,
		);
		expect(empty.container.innerHTML).toBe("");
		expect(container).toBeTruthy();
	});

	test("album genres open the albums view of the music list", () => {
		render(
			<GenreChips
				library="music"
				view="albums"
				genres={[{ name: "Pop" }]}
			/>,
		);
		expect(
			screen.getByRole("link", { name: "Pop" }).getAttribute("href"),
		).toBe("/music?view=albums&genre=Pop");
	});
});

const LIST_CASES: [string, ComponentType, string][] = [
	["movies", MoviesPage, "/movies"],
	["shows", ShowsPage, "/shows"],
	["anime", AnimePage, "/anime"],
];

describe.each(LIST_CASES)("%s genre filter", (library, Page, url) => {
	test("lists the library genres next to the status filter", async () => {
		renderWithClient(<Page />);
		await chooseGenre("Drama");
		await waitFor(() =>
			expect(lastListConfig(url).params.genre).toEqual(["Drama"]),
		);
		expect(get).toHaveBeenCalledWith(`/${library}/genres`);
		expect(lastListConfig(url).paramsSerializer).toEqual(REPEATED_PARAMS);
		expect(lastListConfig(url).params.page).toBe(1);
		expect(window.location.search).toBe("?genre=Drama");
	});

	test("each choice adds a genre and each chip removes one", async () => {
		renderWithClient(<Page />);
		await chooseGenre("Action");
		await chooseGenre("Science Fiction");
		await waitFor(() =>
			expect(lastListConfig(url).params.genre).toEqual([
				"Action",
				"Science Fiction",
			]),
		);
		fireEvent.click(screen.getByRole("button", { name: "Remove Action" }));
		await waitFor(() =>
			expect(lastListConfig(url).params.genre).toEqual([
				"Science Fiction",
			]),
		);
		fireEvent.click(
			screen.getByRole("button", { name: "Remove Science Fiction" }),
		);
		await waitFor(() =>
			expect(lastListConfig(url).params.genre).toBeUndefined(),
		);
		expect(window.location.search).toBe("");
	});

	test("opens filtered by the genres in the address", async () => {
		window.history.replaceState(
			null,
			"",
			`${url}?genre=Drama&genre=Action`,
		);
		renderWithClient(<Page />);
		await waitFor(() =>
			expect(lastListConfig(url).params.genre).toEqual([
				"Drama",
				"Action",
			]),
		);
		expect(
			screen.getByRole("button", { name: "Remove Drama" }),
		).toBeTruthy();
	});

	test("a status change keeps the chosen genres", async () => {
		renderWithClient(<Page />);
		await chooseGenre("Drama");
		fireEvent.click(screen.getByRole("button", { name: "Wanted" }));
		await waitFor(() =>
			expect(lastListConfig(url).params.status).toBe("wanted"),
		);
		expect(lastListConfig(url).params.genre).toEqual(["Drama"]);
	});
});

describe("music genre filter", () => {
	test("filters artists and albums and leaves tracks unfiltered", async () => {
		renderWithClient(<MusicPage />);
		await chooseGenre("Action");
		await waitFor(() =>
			expect(lastListConfig("/music/artists").params.genre).toEqual([
				"Action",
			]),
		);
		expect(lastListConfig("/music/albums").params.genre).toEqual([
			"Action",
		]);
		expect(lastListConfig("/music/tracks").params.genre).toBeUndefined();
		expect(get).toHaveBeenCalledWith("/music/genres");
	});

	test("the tracks view has no genre filter", async () => {
		renderWithClient(<MusicPage />);
		await screen.findByRole("button", { name: "Filter by genre" });
		fireEvent.click(screen.getByRole("button", { name: /^Tracks/ }));
		await waitFor(() =>
			expect(
				screen.queryByRole("button", { name: "Filter by genre" }),
			).toBeNull(),
		);
	});

	test("an album genre link opens the albums view filtered", async () => {
		window.history.replaceState(null, "", "/music?view=albums&genre=Drama");
		renderWithClient(<MusicPage />);
		await waitFor(() =>
			expect(lastListConfig("/music/albums").params).toMatchObject({
				genre: ["Drama"],
				limit: 20,
			}),
		);
	});
});
