import type { QueryClient } from "@tanstack/react-query";
import { NEXT_EPISODE_QUERY_KEY, WATCH_PROGRESS_QUERY_KEY } from "./playback";
import { WATCH_QUERY_KEY } from "./watch";
import { BROWSE_QUERY_KEY } from "./watchBrowse";

// Reloads everything that shows watch progress, after playback saved a position or an item
// was marked watched. Browse lists are marked out of date and refresh their own pages.
export function refreshWatchState(queryClient: QueryClient): void {
	for (const key of [
		WATCH_QUERY_KEY,
		WATCH_PROGRESS_QUERY_KEY,
		NEXT_EPISODE_QUERY_KEY,
	])
		void queryClient.invalidateQueries({ queryKey: [key] });
	void queryClient.invalidateQueries({
		queryKey: [BROWSE_QUERY_KEY],
		refetchType: "none",
	});
}
