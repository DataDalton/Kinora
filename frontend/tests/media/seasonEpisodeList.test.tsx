import { act, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import SeasonEpisodeList from "@/components/SeasonEpisodeList";
import { invalidateMediaItem } from "@/lib/mediaQueries";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => {
	const client = { get: vi.fn(), put: vi.fn() };
	return { default: client, api: client };
});
vi.mock("next/image", () => ({
	default: ({ alt }: { alt: string }) => <span>{alt}</span>,
}));

const get = vi.mocked(api.get);

function season(seasonNumber: number) {
	return {
		id: seasonNumber,
		season_number: seasonNumber,
		title: `Season ${seasonNumber}`,
		overview: null,
		poster_path: null,
		air_date: null,
		episode_count: 1,
		monitored: true,
	};
}

beforeEach(() => {
	get.mockReset();
});

describe("season and episode list", () => {
	test("refetches when the show page invalidates the show", async () => {
		get.mockResolvedValueOnce({
			data: { seasons: [season(1)], total_seasons: 1 },
		});
		const { queryClient } = renderWithClient(
			<SeasonEpisodeList showId={3} />,
		);
		await screen.findAllByText("Season 1");

		// A rescan found a second season.
		get.mockResolvedValueOnce({
			data: { seasons: [season(1), season(2)], total_seasons: 2 },
		});
		act(() => invalidateMediaItem(queryClient, "show", 3));
		await screen.findAllByText("Season 2");
		await waitFor(() =>
			expect(
				get.mock.calls.filter(([url]) => url === "/shows/3/seasons"),
			).toHaveLength(2),
		);
	});

	test("keeps the same season element when the list is read again", async () => {
		get.mockResolvedValueOnce({
			data: { seasons: [season(1)], total_seasons: 1 },
		});
		const { queryClient } = renderWithClient(
			<SeasonEpisodeList showId={3} />,
		);
		const heading = await screen.findByRole("heading", { level: 3 });
		get.mockResolvedValueOnce({
			data: { seasons: [season(1), season(2)], total_seasons: 2 },
		});
		act(() => invalidateMediaItem(queryClient, "show", 3));
		await screen.findAllByText("Season 2");
		expect(screen.getAllByRole("heading", { level: 3 })[0]).toBe(heading);
	});

	test("lists Specials after the regular seasons with the same monitor control", async () => {
		const specials = {
			...season(0),
			title: "Specials",
			monitored: false,
		};
		get.mockResolvedValueOnce({
			data: {
				seasons: [specials, season(2), season(1)],
				total_seasons: 2,
			},
		});
		renderWithClient(<SeasonEpisodeList showId={4} />);

		const headings = await screen.findAllByRole("heading", { level: 3 });
		expect(headings.map((heading) => heading.textContent)).toEqual([
			"Season 1",
			"Season 2",
			"Specials",
		]);
		// The season's own name is not repeated beside the label.
		expect(screen.queryByText("- Specials")).toBeNull();
		expect(screen.getAllByTitle("Monitor season")).toHaveLength(1);
		expect(screen.getAllByTitle("Unmonitor season")).toHaveLength(2);
	});
});
