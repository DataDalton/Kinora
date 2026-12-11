import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import { SoundtrackFor, SoundtrackRow } from "@/components/music/Soundtracks";
import { renderWithClient } from "../renderWithClient";
import { routeGets } from "./musicFixtures";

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
const granted = new Set<string>();
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({
		hasPermission: (permission: string) => granted.has(permission),
	}),
}));

const client = vi.mocked(api);

const ALBUM = {
	id: 9,
	title: "Heat (Music from the Motion Picture)",
	artistId: 4,
	artistName: "Various",
	coverUrl: "https://covers.test/9.jpg",
	coverXlUrl: null,
	year: 1995,
	explicit: false,
	hasFile: true,
	recordType: "album",
};

beforeEach(() => {
	vi.clearAllMocks();
	granted.clear();
	granted.add("music.view");
	routeGets(client.get, {
		"/music/soundtracks/movie/3": { albums: [ALBUM] },
		"/music/soundtracks/show/4": { albums: [] },
		"/music/albums/9/soundtrack-for": {
			titles: [
				{
					mediaType: "movie",
					id: 3,
					title: "Heat",
					year: 1995,
					posterPath: "/heat.jpg",
					source: "tmdb",
				},
			],
		},
		"/music/albums/10/soundtrack-for": { titles: [] },
		"/movies": {
			movies: [{ id: 7, title: "Thief", release_date: "1981-03-27" }],
		},
		"/shows": {
			shows: [
				{ id: 2, title: "Miami Vice", first_air_date: "1984-09-16" },
			],
		},
	});
});

describe("soundtrack row", () => {
	test("a movie page lists its soundtrack albums", async () => {
		renderWithClient(<SoundtrackRow mediaType="movie" mediaId={3} />);
		const row = await screen.findByRole("region", { name: "Soundtrack" });
		const link = within(row).getByText(ALBUM.title).closest("a");
		expect(link?.getAttribute("href")).toBe("/music/album/9");
		expect(within(row).getByText("Various · 1995")).toBeTruthy();
	});

	test("Watch mode links to its own album page", async () => {
		renderWithClient(
			<SoundtrackRow mediaType="movie" mediaId={3} variant="watch" />,
		);
		const row = await screen.findByRole("region", { name: "Soundtrack" });
		expect(
			within(row)
				.getByText(ALBUM.title)
				.closest("a")
				?.getAttribute("href"),
		).toBe("/watch/album/9");
	});

	test("nothing shows without albums or without permission to view music", async () => {
		const { container, unmount } = renderWithClient(
			<SoundtrackRow mediaType="show" mediaId={4} />,
		);
		await waitFor(() =>
			expect(client.get).toHaveBeenCalledWith(
				"/music/soundtracks/show/4",
			),
		);
		expect(container.textContent).toBe("");
		unmount();
		granted.clear();
		client.get.mockClear();
		renderWithClient(<SoundtrackRow mediaType="movie" mediaId={3} />);
		expect(client.get).not.toHaveBeenCalled();
	});
});

describe("soundtrack for", () => {
	test("an album page links to the movies and shows it belongs to", async () => {
		renderWithClient(<SoundtrackFor albumId={9} />);
		const section = await screen.findByRole("region", {
			name: "Soundtrack for",
		});
		expect(
			(await within(section).findByText("Heat (1995)"))
				.closest("a")
				?.getAttribute("href"),
		).toBe("/movies/3");
		// Only people who manage music change the links.
		expect(
			within(section).queryByRole("button", { name: "Unlink Heat" }),
		).toBeNull();
		expect(
			within(section).queryByText("Link to a movie or show"),
		).toBeNull();
	});

	test("an album without links shows nothing to people who cannot manage music", async () => {
		const { container } = renderWithClient(<SoundtrackFor albumId={10} />);
		await waitFor(() =>
			expect(client.get).toHaveBeenCalledWith(
				"/music/albums/10/soundtrack-for",
			),
		);
		expect(container.textContent).toBe("");
	});

	test("people who manage music unlink and link titles", async () => {
		granted.add("music.manage");
		client.delete.mockResolvedValue({ data: null });
		client.put.mockResolvedValue({ data: null });
		renderWithClient(<SoundtrackFor albumId={9} />);
		fireEvent.click(
			await screen.findByRole("button", { name: "Unlink Heat" }),
		);
		expect(client.delete).toHaveBeenCalledWith(
			"/music/albums/9/soundtrack-for/movie/3",
		);

		fireEvent.click(screen.getByText("Link to a movie or show"));
		fireEvent.change(screen.getByLabelText("Find a movie or show"), {
			target: { value: "Mann" },
		});
		fireEvent.click(screen.getByRole("button", { name: "Search titles" }));
		const titles = await screen.findByRole("list", {
			name: "Titles to link",
		});
		expect(within(titles).getByText("Thief (1981)")).toBeTruthy();
		fireEvent.click(within(titles).getByText("Miami Vice (1984)"));
		await waitFor(() =>
			expect(client.put).toHaveBeenCalledWith(
				"/music/albums/9/soundtrack-for",
				{ mediaType: "show", mediaId: 2 },
			),
		);
	});
});
