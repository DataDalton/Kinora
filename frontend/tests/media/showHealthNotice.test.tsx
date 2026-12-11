import { fireEvent, screen } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import ShowHealthNotice from "@/components/ShowHealthNotice";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => {
	const client = { get: vi.fn() };
	return { default: client, api: client };
});

const get = vi.mocked(api.get);

beforeEach(() => {
	get.mockReset();
});

describe("show health notice", () => {
	test("lists Rebels' parts and an unmatched file under Needs attention", async () => {
		get.mockResolvedValueOnce({
			data: {
				folder: "/library/Star Wars Rebels",
				unmatchedFiles: ["Season 02/Twilight Extended Cut.mkv"],
				matchedByTitleOrPart: [
					{
						id: 50,
						seasonNumber: 2,
						episodeNumber: 19,
						title: "Twilight of the Apprentice",
						how: "part",
					},
				],
			},
		});
		renderWithClient(<ShowHealthNotice showId={7} />);

		expect(await screen.findByText("Needs attention")).toBeTruthy();
		expect(
			screen.getByText(
				"1 file matches no episode · 1 episode matched by title or part",
			),
		).toBeTruthy();
		fireEvent.click(screen.getByRole("button"));
		expect(
			screen.getByText("S02E19 Twilight of the Apprentice (in parts)"),
		).toBeTruthy();
		expect(
			screen.getByText("Season 02/Twilight Extended Cut.mkv"),
		).toBeTruthy();
		expect(get).toHaveBeenCalledWith("/shows/7/health");
	});

	test("renders nothing when nothing needs attention", async () => {
		get.mockResolvedValueOnce({
			data: {
				folder: null,
				unmatchedFiles: ["Season 02/Twilight Extended Cut.mkv"],
				matchedByTitleOrPart: [],
			},
		});
		const { container } = renderWithClient(<ShowHealthNotice showId={8} />);
		await vi.waitFor(() => expect(get).toHaveBeenCalled());
		expect(container.textContent).toBe("");
	});
});
