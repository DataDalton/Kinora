import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import AnimePage from "@/app/anime/page";
import MusicPage from "@/app/music/page";
import { buildMediaAddPayload } from "@/lib/mediaAddPayload";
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
// The toolbar records the actions each render hides, so the page's choice can be checked.
const toolbarHidden: unknown[][] = [];
vi.mock("@/components/BulkSelectionToolbar", () => ({
	default: ({ hiddenActions }: { hiddenActions?: unknown[] }) => {
		toolbarHidden.push(hiddenActions ?? []);
		return null;
	},
}));

const get = vi.mocked(api.get);

function row(id: number, name: string) {
	return {
		id,
		title: name,
		name,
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
	get.mockImplementation(async (_url: string, config?: any) => {
		const page = config?.params?.page ?? 1;
		const rows = [row(page * 10 + 1, `Item page ${page}`)];
		return {
			data: {
				anime: rows,
				artists: rows,
				albums: rows,
				tracks: rows,
				total: 60,
			},
		};
	});
});

// The parameters of the most recent request to one endpoint.
function lastParams(url: string): Record<string, unknown> {
	const call = get.mock.calls.filter(([called]) => called === url).at(-1);
	return (call?.[1] as any)?.params ?? {};
}

describe("anime list", () => {
	test("search goes to the server and returns to the first page", async () => {
		renderWithClient(<AnimePage />);
		await screen.findByText("Page 1 of 3");
		fireEvent.click(screen.getByText("Next"));
		await screen.findByText("Page 2 of 3");
		fireEvent.change(
			screen.getByPlaceholderText("Search your anime library..."),
			{ target: { value: "Item" } },
		);
		await screen.findByText("Page 1 of 3");
		await waitFor(() => expect(lastParams("/anime").search).toBe("Item"));
		expect(lastParams("/anime").page).toBe(1);
	});

	test("changing the status filter returns to the first page", async () => {
		renderWithClient(<AnimePage />);
		await screen.findByText("Page 1 of 3");
		fireEvent.click(screen.getByText("Next"));
		await screen.findByText("Page 2 of 3");
		fireEvent.click(screen.getByRole("button", { name: "Wanted" }));
		await screen.findByText("Page 1 of 3");
		expect(lastParams("/anime").status).toBe("wanted");
	});
});

describe("music library", () => {
	test("pages artists on the server and shows the real totals", async () => {
		renderWithClient(<MusicPage />);
		await screen.findByText("Page 1 of 3");
		expect(lastParams("/music/artists")).toMatchObject({
			page: 1,
			limit: 20,
		});
		fireEvent.click(screen.getByText("Next"));
		await screen.findByText("Page 2 of 3");
		expect(lastParams("/music/artists").page).toBe(2);
		expect(screen.getAllByText("(60)").length).toBe(3);
	});

	test("a search or a view change returns to the first page", async () => {
		renderWithClient(<MusicPage />);
		await screen.findByText("Page 1 of 3");
		fireEvent.click(screen.getByText("Next"));
		await screen.findByText("Page 2 of 3");
		fireEvent.change(
			screen.getByPlaceholderText("Search your artists..."),
			{
				target: { value: "Item" },
			},
		);
		await screen.findByText("Page 1 of 3");
		await waitFor(() =>
			expect(lastParams("/music/artists").search).toBe("Item"),
		);
		fireEvent.click(screen.getByText("Next"));
		await screen.findByText("Page 2 of 3");
		fireEvent.click(screen.getByRole("button", { name: /Tracks/ }));
		await screen.findByText("Page 1 of 3");
		expect(lastParams("/music/tracks")).toMatchObject({
			page: 1,
			limit: 20,
			search: "Item",
		});
	});

	test("the tracks view hides the bulk actions tracks do not support", async () => {
		renderWithClient(<MusicPage />);
		await screen.findByText("Page 1 of 3");
		expect(toolbarHidden.at(-1)).toEqual([]);
		fireEvent.click(screen.getByRole("button", { name: /Tracks/ }));
		await waitFor(() =>
			expect(toolbarHidden.at(-1)).toEqual([
				"rename",
				"add-tags",
				"remove-tags",
				"change-profile",
			]),
		);
	});

	test("offers library import to an admin", async () => {
		renderWithClient(<MusicPage />);
		await screen.findByText("Page 1 of 3");
		expect(screen.getByText("Import Library")).toBeTruthy();
	});
});

describe("add payloads", () => {
	const selections = {
		monitored: true,
		media_profile_id: 3,
		root_folder_id: 7,
	};

	test("a track sends its title and its Deezer album under its own field", () => {
		const payload = buildMediaAddPayload(
			"track",
			{ id: 11, title: "Song", album: { id: 22, title: "Record" } },
			selections,
		);
		expect(payload).toMatchObject({
			title: "Song",
			deezer_id: 11,
			album_deezer_id: 22,
			root_folder_id: 7,
		});
		expect(payload).not.toHaveProperty("album_id");
		expect(payload).not.toHaveProperty("tmdb_id");
	});

	test("an album sends its title, covers and Deezer artist", () => {
		const payload = buildMediaAddPayload(
			"album",
			{
				id: 33,
				title: "Record",
				cover: "c",
				cover_medium: "cm",
				cover_big: "cb",
				cover_xl: "cx",
				artist: { id: 44, name: "Band" },
			},
			selections,
		);
		expect(payload).toMatchObject({
			title: "Record",
			deezer_id: 33,
			cover_medium: "cm",
			cover_big: "cb",
			artist_deezer_id: 44,
		});
		expect(payload).not.toHaveProperty("artist_id");
	});

	test("an artist sends every picture size", () => {
		const payload = buildMediaAddPayload(
			"artist",
			{
				id: 55,
				name: "Band",
				picture: "p",
				picture_medium: "pm",
				picture_big: "pb",
				picture_xl: "px",
			},
			selections,
		);
		expect(payload).toMatchObject({
			name: "Band",
			picture: "p",
			picture_medium: "pm",
			picture_big: "pb",
			picture_xl: "px",
		});
	});

	test("movies, shows and anime keep their root folder", () => {
		expect(buildMediaAddPayload("movie", { id: 1 }, selections)).toEqual({
			...selections,
			tmdb_id: 1,
		});
		expect(
			buildMediaAddPayload("anime", { id: 2 }, selections),
		).toMatchObject({ anilist_id: 2, root_folder_id: 7 });
	});
});
