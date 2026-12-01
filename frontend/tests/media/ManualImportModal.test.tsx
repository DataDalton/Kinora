import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import ManualImportModal from "@/components/ManualImportModal";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => {
	const client = { get: vi.fn(), post: vi.fn() };
	return { default: client, api: client };
});

const get = vi.mocked(api.get);
const post = vi.mocked(api.post);

beforeEach(() => {
	get.mockReset();
	post.mockReset();
	// The list endpoints wrap their rows, the way shows.py and anime.py answer.
	get.mockImplementation(async (url: string) => {
		if (url === "/shows/5/seasons") {
			return {
				data: {
					seasons: [
						{
							id: 51,
							season_number: 2,
							title: "",
							episode_count: 1,
						},
					],
					total_seasons: 1,
				},
			};
		}
		if (url === "/shows/5/seasons/2/episodes") {
			return {
				data: {
					episodes: [
						{
							id: 901,
							season_number: 2,
							episode_number: 3,
							title: "Pilot",
							has_file: false,
						},
					],
				},
			};
		}
		if (url === "/anime/8/episodes") {
			return {
				data: {
					episodes: [
						{
							id: 77,
							season_number: 1,
							episode_number: 12,
							title: "Finale",
							has_file: false,
						},
					],
					total_episodes: 12,
					absolute_numbering: true,
				},
			};
		}
		throw new Error(`unexpected request ${url}`);
	});
	post.mockResolvedValue({ data: { success: true } });
});

function choose(dropdown: string, option: RegExp) {
	fireEvent.click(screen.getByRole("button", { name: dropdown }));
	fireEvent.click(screen.getByRole("option", { name: option }));
}

describe("manual import", () => {
	test("a show episode is picked from the wrapped lists and sent as episode_id", async () => {
		renderWithClient(
			<ManualImportModal
				isOpen
				onClose={() => {}}
				mediaType="show"
				mediaId={5}
				mediaTitle="Show"
			/>,
		);
		fireEvent.change(
			screen.getByPlaceholderText("/path/to/media/file.mkv"),
			{ target: { value: "/media/show/s02e03.mkv" } },
		);
		await screen.findByRole("button", { name: "Select Season" });
		choose("Select Season", /Season 2/);
		await screen.findByRole("button", { name: "Select Episode" });
		choose("Select Episode", /S02E03 - Pilot/);
		fireEvent.click(screen.getByText("Import File"));
		await waitFor(() =>
			expect(post).toHaveBeenCalledWith(
				"/files/show/5/manual-import",
				expect.objectContaining({
					file_path: "/media/show/s02e03.mkv",
					episode_id: 901,
				}),
			),
		);
	});

	test("an anime episode comes from the wrapped episode list", async () => {
		renderWithClient(
			<ManualImportModal
				isOpen
				onClose={() => {}}
				mediaType="anime"
				mediaId={8}
				mediaTitle="Anime"
			/>,
		);
		fireEvent.change(
			screen.getByPlaceholderText("/path/to/media/file.mkv"),
			{ target: { value: "/media/anime/12.mkv" } },
		);
		await screen.findByRole("button", { name: "Select Episode" });
		choose("Select Episode", /Episode 12 - Finale/);
		fireEvent.click(screen.getByText("Import File"));
		await waitFor(() =>
			expect(post).toHaveBeenCalledWith(
				"/files/anime/8/manual-import",
				expect.objectContaining({ episode_id: 77 }),
			),
		);
	});
});
