import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import DiscoverPage from "@/app/discover/page";
import SearchPage from "@/app/search/page";
import {
	discoverSearchHref,
	searchRedirectHref,
	withSearch,
} from "@/app/discover/searchLink";
import { sortResults } from "@/app/discover/DiscoverSearchResults";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => {
	const client = {
		get: vi.fn(),
		post: vi.fn(),
		put: vi.fn(),
		delete: vi.fn(),
	};
	return { default: client, api: client };
});

// The URL the page reads, changed by router.replace like the real router does.
let currentParams = new URLSearchParams();
const replace = vi.fn((href: string) => {
	currentParams = new URLSearchParams(href.split("?")[1] ?? "");
});
vi.mock("next/navigation", () => ({
	useRouter: () => ({ push: vi.fn(), replace }),
	useSearchParams: () => currentParams,
}));
vi.mock("next/image", () => ({
	default: ({ src, alt }: { src: string; alt: string }) => (
		// eslint-disable-next-line @next/next/no-img-element -- A plain image stands in for next/image in tests.
		<img src={src} alt={alt} />
	),
}));
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({
		hasPermission: () => true,
		canManage: () => true,
		canRequest: () => true,
		canView: () => true,
	}),
}));
vi.mock("@/components/toast/ToastProvider", () => ({
	useToast: () => ({ success: vi.fn(), error: vi.fn() }),
}));

const get = vi.mocked(api.get);

const TRENDING = {
	results: [
		{
			id: 1,
			title: "Trending-Title",
			poster_path: null,
			backdrop_path: null,
			vote_average: 7,
			media_type: "movie",
		},
	],
};
const RESULTS = [
	{
		id: 2,
		title: "Found-Movie",
		overview: "",
		poster_path: null,
		backdrop_path: null,
		vote_average: 6.5,
		release_date: "2020-01-01",
		media_type: "movie",
	},
	{
		id: 3,
		title: "Another-Movie",
		overview: "",
		poster_path: null,
		backdrop_path: null,
		vote_average: 8.1,
		release_date: "2022-01-01",
		media_type: "movie",
	},
];

beforeEach(() => {
	currentParams = new URLSearchParams();
	replace.mockClear();
	get.mockReset();
	get.mockImplementation(async (url: string) => {
		if (url === "/discover/genres") return { data: [] };
		if (url === "/media-types/")
			return {
				data: {
					media_types: [],
					scopes: [
						{ id: "movie", label: "Movies", search_type: "movie" },
					],
				},
			};
		if (url.startsWith("/discover/")) return { data: TRENDING };
		if (url === "/search/") return { data: RESULTS };
		throw new Error(`unexpected ${url}`);
	});
});

describe("search links", () => {
	test("old search links open the search on Discover", () => {
		expect(searchRedirectHref(new URLSearchParams("q=dune"))).toBe(
			"/discover?q=dune",
		);
		expect(
			searchRedirectHref(new URLSearchParams("type=music&query=a b")),
		).toBe("/discover?type=music&q=a+b");
		expect(searchRedirectHref(new URLSearchParams("type=movie"))).toBe(
			"/discover?type=movie",
		);
		expect(searchRedirectHref(new URLSearchParams())).toBe("/discover");
		expect(discoverSearchHref("x", "all")).toBe("/discover?q=x");
	});

	test("changing the search keeps the tab and drops the old query name", () => {
		expect(
			withSearch(
				new URLSearchParams("tab=movies&query=old"),
				"new",
				"all",
			),
		).toBe("/discover?tab=movies&q=new");
		expect(
			withSearch(new URLSearchParams("q=old&type=show"), "", "all"),
		).toBe("/discover");
	});

	test("the search page sends its query to Discover", async () => {
		currentParams = new URLSearchParams("q=heat&type=movie");
		renderWithClient(<SearchPage />);
		await waitFor(() =>
			expect(replace).toHaveBeenCalledWith("/discover?type=movie&q=heat"),
		);
	});

	test("results sort by rating and title", () => {
		expect(
			sortResults(RESULTS as never, "rating-desc").map((r) => r.id),
		).toEqual([3, 2]);
		expect(sortResults(RESULTS as never, "title").map((r) => r.id)).toEqual(
			[3, 2],
		);
	});
});

describe("Discover page search", () => {
	test("an empty query shows the discover rows", async () => {
		renderWithClient(<DiscoverPage />);
		expect(await screen.findAllByText("Trending-Title")).toBeTruthy();
		expect(screen.getByText("Trending Now")).toBeTruthy();
		expect(get).not.toHaveBeenCalledWith("/search/", expect.anything());
	});

	test("typing switches to results in place, and clearing returns", async () => {
		renderWithClient(<DiscoverPage />);
		await screen.findAllByText("Trending-Title");

		fireEvent.change(screen.getByLabelText("Search for a title"), {
			target: { value: "found" },
		});
		expect(screen.queryByText("Trending Now")).toBeNull();
		expect(await screen.findByText("Found-Movie")).toBeTruthy();
		expect(screen.getByText("Another-Movie")).toBeTruthy();
		expect(screen.getByText("2 results found")).toBeTruthy();
		expect(replace).toHaveBeenCalledWith("/discover?q=found", {
			scroll: false,
		});
		expect(get).toHaveBeenCalledWith("/search/", {
			params: { query: "found", media_type: "all" },
		});

		fireEvent.click(screen.getByRole("button", { name: "Clear search" }));
		expect(await screen.findByText("Trending Now")).toBeTruthy();
		expect(screen.queryByText("Found-Movie")).toBeNull();
		expect(replace).toHaveBeenLastCalledWith("/discover", {
			scroll: false,
		});
	});

	test("a query in the URL opens the results with its media type", async () => {
		currentParams = new URLSearchParams("q=found&type=movie");
		renderWithClient(<DiscoverPage />);
		expect(await screen.findByText("Found-Movie")).toBeTruthy();
		expect(
			(screen.getByLabelText("Search for a title") as HTMLInputElement)
				.value,
		).toBe("found");
		expect(get).toHaveBeenCalledWith("/search/", {
			params: { query: "found", media_type: "movie" },
		});
		expect(get).not.toHaveBeenCalledWith("/discover/trending");
	});
});
