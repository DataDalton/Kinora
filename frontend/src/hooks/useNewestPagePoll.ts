import {
	useQuery,
	useQueryClient,
	type InfiniteData,
	type QueryKey,
} from "@tanstack/react-query";

// How often the newest rows of a history are read while it is on screen.
export const HISTORY_POLL_MS = 30_000;

// Puts freshly read newest rows in front of the loaded ones and cuts the result into pages
// of the same size. Returns null when the two do not line up, because more rows arrived than
// one page holds or because rows were removed. The loaded pages then have to be read again.
export function mergeNewestRows<Row extends { id: number }>(
	loadedPages: Row[][],
	newest: Row[],
	pageSize: number,
): Row[][] | null {
	const loaded = loadedPages.flat();
	// Everything there is fits in the page that was read.
	if (newest.length < pageSize) return [newest];
	const seam = loaded.findIndex(
		(row) => row.id === newest[newest.length - 1].id,
	);
	if (seam < 0) return null;
	const newestIds = new Set(newest.map((row) => row.id));
	const merged = [
		...newest,
		...loaded.slice(seam + 1).filter((row) => !newestIds.has(row.id)),
	];
	const hasOlder = loadedPages[loadedPages.length - 1].length === pageSize;
	if (hasOlder && merged.length < loaded.length) return null;
	// Older rows past the loaded range are read again when the history grows downwards.
	const kept = hasOlder ? merged.slice(0, loaded.length) : merged;
	const pages: Row[][] = [];
	for (let at = 0; at < kept.length; at += pageSize)
		pages.push(kept.slice(at, at + pageSize));
	return pages;
}

// Keeps a history that loads page by page current without reading every loaded page. refresh
// answers the loaded pages brought up to date, or null when they all have to be read again.
export function useNewestPagePoll<Page>({
	queryKey,
	refresh,
	enabled,
}: {
	queryKey: QueryKey;
	refresh: (loaded: Page[]) => Promise<Page[] | null>;
	enabled: boolean;
}): void {
	const queryClient = useQueryClient();
	useQuery({
		queryKey: ["newest-page", ...queryKey],
		queryFn: async () => {
			const read = () =>
				queryClient.getQueryState<InfiniteData<Page, number>>(queryKey);
			const before = read();
			if (!before?.data || before.fetchStatus !== "idle")
				return Date.now();
			const pages = await refresh(before.data.pages);
			// Older pages that load meanwhile would be lost, so the refresh gives way to them.
			const after = read();
			if (after?.data !== before.data || after.fetchStatus !== "idle")
				return Date.now();
			if (pages === null) {
				void queryClient.invalidateQueries({ queryKey });
				return Date.now();
			}
			const { pageParams } = before.data;
			queryClient.setQueryData<InfiniteData<Page, number>>(queryKey, {
				pages,
				pageParams: pages.map((_, index) => pageParams[index] ?? 0),
			});
			return Date.now();
		},
		enabled,
		staleTime: HISTORY_POLL_MS,
		refetchInterval: HISTORY_POLL_MS,
	});
}
