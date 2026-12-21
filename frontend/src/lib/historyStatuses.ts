import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";

// The downloads listed in the history of the Activity page.
export const DOWNLOAD_HISTORY_KEY = ["activity-download-history"];

// The download history statuses that count as active, completed and failed, from GET /history/statuses.
export interface HistoryStatusGroups {
	active: string[];
	completed: string[];
	failed: string[];
}

export function useHistoryStatuses() {
	return useQuery({
		queryKey: ["history-statuses"],
		queryFn: async () =>
			(await api.get("/history/statuses")).data as HistoryStatusGroups,
		staleTime: Infinity,
	});
}

// Splits downloads into the backend's active, completed and failed groups. Every group is
// empty until the groups have loaded.
export function groupDownloads<T extends { status: string }>(
	downloads: T[],
	groups: HistoryStatusGroups | undefined,
): { active: T[]; completed: T[]; failed: T[] } {
	const pick = (statuses: string[] | undefined) =>
		downloads.filter((download) =>
			(statuses ?? []).includes(download.status),
		);
	return {
		active: pick(groups?.active),
		completed: pick(groups?.completed),
		failed: pick(groups?.failed),
	};
}
