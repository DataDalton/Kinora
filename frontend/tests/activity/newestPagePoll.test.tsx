import { act, screen } from "@testing-library/react";
import { useInfiniteQuery } from "@tanstack/react-query";
import { afterEach, describe, expect, test, vi } from "vitest";
import {
	HISTORY_POLL_MS,
	mergeNewestRows,
	useNewestPagePoll,
} from "@/hooks/useNewestPagePoll";
import { renderWithClient } from "../renderWithClient";

const rows = (...ids: number[]) => ids.map((id) => ({ id }));
const ids = (pages: { id: number }[][] | null) =>
	pages?.map((page) => page.map((row) => row.id));

describe("newest rows of a history", () => {
	test("go in front, and the loaded range keeps its length", () => {
		expect(
			ids(
				mergeNewestRows(
					[rows(6, 5, 4), rows(3, 2, 1)],
					rows(7, 6, 5),
					3,
				),
			),
		).toEqual([
			[7, 6, 5],
			[4, 3, 2],
		]);
	});

	test("keep every row when the end of the history is loaded", () => {
		expect(
			ids(mergeNewestRows([rows(6, 5, 4), rows(3)], rows(7, 6, 5), 3)),
		).toEqual([
			[7, 6, 5],
			[4, 3],
		]);
	});

	test("replace a row that moved to the top", () => {
		expect(
			ids(
				mergeNewestRows(
					[rows(6, 5, 4), rows(3, 2, 1)],
					rows(2, 6, 5),
					3,
				),
			),
		).toEqual([
			[2, 6, 5],
			[4, 3, 1],
		]);
	});

	test("ask for everything again when they do not line up", () => {
		const loaded = [rows(6, 5, 4), rows(3, 2, 1)];
		expect(mergeNewestRows(loaded, rows(20, 19, 18), 3)).toBeNull();
		// Row 5 was removed, so the loaded range has a gap at its end.
		expect(mergeNewestRows(loaded, rows(6, 4, 3), 3)).toBeNull();
	});
});

describe("polling", () => {
	afterEach(() => void vi.useRealTimers());

	test("reads one page a round, however many are loaded", async () => {
		vi.useFakeTimers({ shouldAdvanceTime: true });
		const KEY = ["history"];
		const loadPage = vi.fn(async (page: number) =>
			page === 0 ? rows(4, 3) : rows(2, 1),
		);
		const loadNewest = vi.fn(async () => rows(5, 4));
		function History() {
			const query = useInfiniteQuery({
				queryKey: KEY,
				queryFn: ({ pageParam }) => loadPage(pageParam),
				initialPageParam: 0,
				getNextPageParam: (_, pages) => pages.length,
				staleTime: Infinity,
			});
			useNewestPagePoll<{ id: number }[]>({
				queryKey: KEY,
				refresh: async (loaded) =>
					mergeNewestRows(loaded, await loadNewest(), 2),
				enabled: query.isSuccess,
			});
			return (
				<button onClick={() => query.fetchNextPage()}>
					{query.data?.pages
						.flat()
						.map((row) => row.id)
						.join(" ")}
				</button>
			);
		}
		renderWithClient(<History />);
		await screen.findByText("5 4");
		act(() => screen.getByRole("button").click());
		await screen.findByText("5 4 2 1");
		loadPage.mockClear();
		loadNewest.mockClear();
		loadNewest.mockResolvedValue(rows(6, 5));
		// 4 was pushed out of the newest page, and stays known from the loaded rows.
		await act(() => vi.advanceTimersByTimeAsync(HISTORY_POLL_MS + 10));
		await screen.findByText("6 5 4 2");
		expect(loadNewest).toHaveBeenCalledTimes(1);
		expect(loadPage).not.toHaveBeenCalled();
	});
});
