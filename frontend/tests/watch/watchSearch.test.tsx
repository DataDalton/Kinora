import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import WatchSearch, {
	searchHref,
	searchTypeOf,
} from "@/components/watch/WatchSearch";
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
vi.mock("next/navigation", () => ({
	useRouter: () => ({ push: vi.fn(), replace: vi.fn(), back: vi.fn() }),
	usePathname: () => "/watch/search",
}));
vi.mock("@/components/player/MusicPlayerContext", () => ({
	useMusicPlayer: () => ({ playQueue: vi.fn(), current: null }),
	useMusicProgress: () => ({ position: 0, duration: 0 }),
}));

const requestable = new Set<string>();
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({
		canRequest: (mediaType: string) => requestable.has(mediaType),
	}),
}));

const get = vi.mocked(api.get);
const post = vi.mocked(api.post);

const results = {
	library: [
		{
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
		},
	],
	requestable: [
		{
			mediaType: "movie",
			externalId: 900,
			title: "Night Train 2",
			year: 2025,
			posterPath: "/p.jpg",
			overview: "More trains.",
			requestStatus: null,
		},
		{
			mediaType: "show",
			externalId: 901,
			title: "Night Shift",
			year: 2019,
			posterPath: null,
			overview: null,
			requestStatus: "pending",
		},
	],
};

beforeEach(() => {
	get.mockReset();
	post.mockReset();
	requestable.clear();
	requestable.add("movie");
	requestable.add("show");
	get.mockResolvedValue({ data: results });
});

describe("Watch search", () => {
	test("shows library matches first, then titles to request", async () => {
		renderWithClient(<WatchSearch initialQuery="night" />);
		const library = await screen.findByRole("region", {
			name: "In your library",
		});
		expect(
			within(library)
				.getByRole("link", { name: /Night Train/ })
				.getAttribute("href"),
		).toBe("/watch/movie/7");
		const missing = screen.getByRole("region", {
			name: "Not in your library yet",
		});
		expect(within(missing).getByText("Night Train 2")).toBeTruthy();
		expect(within(missing).getByText("Requested")).toBeTruthy();
		expect(get).toHaveBeenCalledWith("/watch/search", {
			params: { q: "night" },
		});
		const sections = screen.getAllByRole("region");
		expect(sections[0]).toBe(library);
	});

	test("Request sends the item to the requests API and shows the new state", async () => {
		post.mockResolvedValue({
			data: { id: 3, status: "pending", mediaType: "movie" },
		});
		renderWithClient(<WatchSearch initialQuery="night" />);
		fireEvent.click(
			await screen.findByRole("button", {
				name: "Request Night Train 2",
			}),
		);
		await waitFor(() =>
			expect(post).toHaveBeenCalledWith(
				"/requests",
				expect.objectContaining({
					mediaType: "movie",
					externalId: 900,
					title: "Night Train 2",
					year: 2025,
				}),
			),
		);
		expect(await screen.findAllByText("Requested")).toHaveLength(2);
		expect(
			screen.queryByRole("button", { name: "Request Night Train 2" }),
		).toBeNull();
	});

	test("hides the Request button without request permission", async () => {
		requestable.clear();
		renderWithClient(<WatchSearch initialQuery="night" />);
		expect(await screen.findByText("Night Train 2")).toBeTruthy();
		expect(screen.queryByRole("button", { name: /^Request/ })).toBeNull();
	});

	test("waits for two letters before searching", async () => {
		renderWithClient(<WatchSearch initialQuery="n" />);
		expect(
			screen.getByText("Type at least two letters to search."),
		).toBeTruthy();
		expect(get).not.toHaveBeenCalled();
	});

	test("reads a mixed result list where requestable entries are marked", async () => {
		get.mockResolvedValue({
			data: {
				results: [
					{ ...results.library[0] },
					{ ...results.requestable[0], requestable: true },
				],
			},
		});
		renderWithClient(<WatchSearch initialQuery="night" />);
		expect(
			await screen.findByRole("button", {
				name: "Request Night Train 2",
			}),
		).toBeTruthy();
		expect(
			screen.getByRole("link", { name: /Night Train, 2021/ }),
		).toBeTruthy();
	});

	test("type chips narrow both lists and report the type for the address", async () => {
		const onQueryChange = vi.fn();
		renderWithClient(
			<WatchSearch
				initialQuery="night"
				initialType="anime"
				onQueryChange={onQueryChange}
			/>,
		);
		await waitFor(() =>
			expect(get).toHaveBeenCalledWith("/watch/search", {
				params: { q: "night", type: "anime" },
			}),
		);
		const chips = screen.getByRole("group", { name: "Type" });
		expect(
			within(chips)
				.getByRole("button", { name: "Anime" })
				.getAttribute("aria-pressed"),
		).toBe("true");
		fireEvent.click(within(chips).getByRole("button", { name: "Movies" }));
		expect(onQueryChange).toHaveBeenLastCalledWith("night", "movie");
		await waitFor(() =>
			expect(get).toHaveBeenCalledWith("/watch/search", {
				params: { q: "night", type: "movie" },
			}),
		);
		fireEvent.click(within(chips).getByRole("button", { name: "All" }));
		expect(onQueryChange).toHaveBeenLastCalledWith("night", null);
	});

	test("reads and writes the search address", () => {
		expect(searchTypeOf("music")).toBe("music");
		expect(searchTypeOf("album")).toBeNull();
		expect(searchTypeOf(null)).toBeNull();
		expect(searchHref("big buck", "show")).toBe(
			"/watch/search?q=big+buck&type=show",
		);
		expect(searchHref("", null)).toBe("/watch/search");
	});
});
