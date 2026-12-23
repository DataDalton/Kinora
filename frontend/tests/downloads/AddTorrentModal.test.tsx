import { fireEvent, screen, waitFor } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";
import { api } from "@/lib/api";
import AddTorrentModal from "@/app/downloads/components/AddTorrentModal";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => ({ api: { get: vi.fn() } }));

const CATALOG = {
	media_types: [
		{
			key: "movie",
			label: "Movie",
			plural_label: "Movies",
			scope: "movies",
			scope_label: "Movies",
			path: "/movies/{id}",
			api_path: "/movies",
			download_as: "movie",
			category: "movies",
			has_folder: true,
		},
		{
			key: "show",
			label: "TV Show",
			plural_label: "TV Shows",
			scope: "shows",
			scope_label: "TV Shows",
			path: "/shows/{id}",
			api_path: "/shows",
			download_as: "show",
			category: "tv",
			has_folder: true,
		},
	],
	scopes: [],
};

describe("AddTorrentModal", () => {
	test("the category is picked from the served download categories and sent with the link", async () => {
		vi.mocked(api.get).mockResolvedValue({ data: CATALOG });
		const onSubmit = vi.fn().mockResolvedValue(undefined);
		renderWithClient(
			<AddTorrentModal onClose={vi.fn()} onSubmit={onSubmit} />,
		);

		fireEvent.change(
			screen.getByPlaceholderText("magnet:?xt=urn:btih:..."),
			{
				target: { value: "magnet:?xt=urn:btih:abc" },
			},
		);
		fireEvent.click(screen.getByRole("button", { name: "Category" }));
		fireEvent.click(
			await screen.findByRole("option", { name: "TV Shows" }),
		);
		fireEvent.click(screen.getByRole("button", { name: "Add Torrent" }));

		await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1));
		expect(onSubmit.mock.calls[0][0].category).toBe("tv");
	});

	test("no category is sent when None is left selected", async () => {
		vi.mocked(api.get).mockResolvedValue({ data: CATALOG });
		const onSubmit = vi.fn().mockResolvedValue(undefined);
		renderWithClient(
			<AddTorrentModal onClose={vi.fn()} onSubmit={onSubmit} />,
		);
		fireEvent.change(
			screen.getByPlaceholderText("magnet:?xt=urn:btih:..."),
			{
				target: { value: "magnet:?xt=urn:btih:abc" },
			},
		);
		fireEvent.click(screen.getByRole("button", { name: "Add Torrent" }));
		await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1));
		expect(onSubmit.mock.calls[0][0].category).toBeUndefined();
	});

	test("a picked title is sent in place of a category and a save path", async () => {
		const match = (id: number, media_type: string, title: string) => ({
			id,
			media_type,
			title,
			poster_path: null,
			detail: "2008",
		});
		vi.mocked(api.get).mockImplementation(async (url: string) => ({
			data:
				url === "/library-search"
					? [
							match(3, "artist", "Bunny Band"),
							match(7, "movie", "Big Buck Bunny"),
						]
					: CATALOG,
		}));
		const onSubmit = vi.fn().mockResolvedValue(undefined);
		renderWithClient(
			<AddTorrentModal onClose={vi.fn()} onSubmit={onSubmit} />,
		);
		fireEvent.change(
			screen.getByPlaceholderText("magnet:?xt=urn:btih:..."),
			{ target: { value: "magnet:?xt=urn:btih:abc" } },
		);
		fireEvent.change(screen.getByLabelText("Library title (optional)"), {
			target: { value: "bunny" },
		});
		fireEvent.click(await screen.findByText("Big Buck Bunny"));
		expect(screen.queryByText("Bunny Band")).toBeNull();
		expect(screen.queryByText("Category (optional)")).toBeNull();
		fireEvent.click(screen.getByRole("button", { name: "Add Torrent" }));
		await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1));
		expect(onSubmit.mock.calls[0][0]).toEqual({
			url: "magnet:?xt=urn:btih:abc",
			media_type: "movie",
			media_id: 7,
			confirmed_mesh_warning: false,
		});
	});
});
