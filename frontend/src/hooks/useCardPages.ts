import { useEffect, useRef } from "react";
import {
	hashKey,
	useInfiniteQuery,
	useQueryClient,
	type InfiniteData,
	type QueryClient,
	type QueryKey,
} from "@tanstack/react-query";

// Age after which a list is checked again when it comes back on screen.
export const CHECK_AFTER_MS = 30_000;
// Age after which every loaded page is read again, even when the first one is unchanged.
export const RELOAD_AFTER_MS = 5 * 60_000;
// Pages read at the same time while a whole list reloads.
const PARALLEL_PAGES = 4;

interface CardPage {
	items: unknown[];
	more: boolean;
}

type CardPages<Page> = InfiniteData<Page, number>;

// Brings a loaded list up to date. The first page alone is read when the list is only a
// little old, and the other pages follow when it changed, when the list was marked out of
// date or when it is old. The list on screen is replaced in one step.
export async function refreshCardPages<Page extends CardPage>(
	queryClient: QueryClient,
	queryKey: QueryKey,
	loadPage: (offset: number) => Promise<Page>,
): Promise<void> {
	const state = queryClient.getQueryState<CardPages<Page>>(queryKey);
	const loaded = state?.data;
	if (!state || !loaded || state.fetchStatus !== "idle") return;
	const age = Date.now() - state.dataUpdatedAt;
	if (!state.isInvalidated && age < CHECK_AFTER_MS) return;

	const pages = [await loadPage(0)];
	const unchanged = hashKey([pages[0]]) === hashKey([loaded.pages[0]]);
	if (unchanged && !state.isInvalidated && age < RELOAD_AFTER_MS) return;

	const offsets = loaded.pageParams;
	for (let at = 1; at < offsets.length; at += PARALLEL_PAGES) {
		pages.push(
			...(await Promise.all(
				offsets.slice(at, at + PARALLEL_PAGES).map(loadPage),
			)),
		);
	}
	const last = pages.findIndex((page) => !page.more);
	const count = last < 0 ? pages.length : last + 1;

	// A page that was loaded meanwhile would be lost, so the refresh gives way to it.
	const current = queryClient.getQueryState<CardPages<Page>>(queryKey);
	if (current?.data !== loaded || current.fetchStatus !== "idle") return;
	queryClient.setQueryData<CardPages<Page>>(queryKey, {
		pages: pages.slice(0, count),
		pageParams: offsets.slice(0, count),
	});
}

// A list of cards that loads page by page while it scrolls. Coming back to it shows the
// loaded pages at once and refreshes them in the background through refreshCardPages.
export function useCardPages<Page extends CardPage>(
	queryKey: QueryKey,
	loadPage: (offset: number) => Promise<Page>,
) {
	const queryClient = useQueryClient();
	const query = useInfiniteQuery({
		queryKey,
		queryFn: ({ pageParam }) => loadPage(pageParam),
		initialPageParam: 0,
		getNextPageParam: (lastPage: Page, pages: Page[]) =>
			lastPage.more
				? pages.reduce((count, page) => count + page.items.length, 0)
				: undefined,
		// The effect below refreshes the pages, so the query itself never reloads them one
		// after another. isStale is then only true for a list marked out of date.
		staleTime: Infinity,
		refetchOnMount: false,
	});

	const latestRef = useRef({ queryKey, loadPage });
	useEffect(() => {
		latestRef.current = { queryKey, loadPage };
	});
	const listHash = hashKey(queryKey);
	const { isStale } = query;
	useEffect(() => {
		const latest = latestRef.current;
		// A failed refresh leaves the loaded pages on screen.
		refreshCardPages(queryClient, latest.queryKey, latest.loadPage).catch(
			() => {},
		);
	}, [queryClient, listHash, isStale]);

	return query;
}
