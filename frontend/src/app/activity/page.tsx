"use client";

import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import PageHeader from "@/components/PageHeader";
import { usePermissions } from "@/contexts/PermissionContext";
import { getDownloadStats, listTorrents } from "@/lib/api/downloads";
import { COMPUTE_POOL_QUERY_KEY, getPoolOverview } from "@/lib/api/computePool";
import { groupDownloads, useHistoryStatuses } from "@/lib/historyStatuses";
import { pageWidthClass } from "@/lib/pageLayout";
import NowPlayingPanel from "@/components/NowPlayingPanel";
import ActivitySummary, {
	networkOut,
} from "@/components/activity/ActivitySummary";
import ServerLoadPanel from "@/components/activity/ServerLoadPanel";
import DownloadsInProgress from "@/components/activity/DownloadsInProgress";
import ActivityHistory from "@/components/activity/ActivityHistory";
import type { DownloadRow, HeldDownload } from "@/components/activity/types";
import {
	ACTIVITY_PERMISSION,
	usePlaybackActivity,
} from "@/lib/playbackActivity";

// The pool list refreshes at the same pace as the Settings panel that manages it.
const POOL_REFRESH_MS = 10_000;

export default function ActivityPage() {
	const { hasPermission } = usePermissions();
	const canViewDownloads = hasPermission("system.downloads");
	// Playback, load and pool figures cover every account, so they need the dashboard permission.
	const canViewPlayback = hasPermission(ACTIVITY_PERMISSION);

	const playback = usePlaybackActivity(canViewPlayback);
	const activity = canViewPlayback ? playback.activity : null;

	const { data: pool } = useQuery({
		queryKey: [COMPUTE_POOL_QUERY_KEY],
		queryFn: getPoolOverview,
		refetchInterval: POOL_REFRESH_MS,
		enabled: canViewPlayback,
		retry: false,
	});

	const { data: downloads } = useQuery({
		queryKey: ["download-history"],
		queryFn: async () => {
			try {
				const response = await api.get("/history/", {
					params: { limit: 50 },
				});
				return (response.data || []) as DownloadRow[];
			} catch (error) {
				return [] as DownloadRow[];
			}
		},
		refetchInterval: 5000,
		// Always refetch on arrival, since downloads change while the page is closed.
		staleTime: 0,
	});

	const { data: holdData } = useQuery({
		queryKey: ["mesh-download-holds"],
		queryFn: async () => {
			try {
				const response = await api.get("/mesh/holds");
				return (response.data?.holds ?? []) as HeldDownload[];
			} catch (error) {
				return [] as HeldDownload[];
			}
		},
		refetchInterval: 15000,
	});
	const holds = holdData ?? [];

	const { data: clientStats } = useQuery({
		queryKey: ["downloads-stats-widget"],
		queryFn: () => getDownloadStats(),
		refetchInterval: 5000,
		enabled: canViewDownloads,
	});

	// The same torrent list the Downloads page reads, shared through its query key.
	const { data: torrentsData } = useQuery({
		queryKey: ["downloads-torrents"],
		queryFn: () => listTorrents(),
		refetchInterval: 5000,
		enabled: canViewDownloads,
	});
	// Torrents with no download history row, such as ones added by hand without a library
	// item or added straight in qBittorrent. History only holds downloads tied to an item.
	const unlinkedTorrents = (torrentsData?.torrents ?? []).filter(
		(torrent) => torrent.download_status === null,
	);

	const { data: statusGroups } = useHistoryStatuses();
	const { active: activeDownloads } = groupDownloads<DownloadRow>(
		downloads ?? [],
		statusGroups,
	);

	const downloadSummary =
		canViewDownloads && clientStats?.configured
			? {
					downloading: clientStats.counts?.downloading ?? 0,
					seeding: clientStats.counts?.seeding ?? 0,
					downloadSpeed: clientStats.download_speed ?? 0,
					uploadSpeed: clientStats.upload_speed ?? 0,
				}
			: null;

	return (
		<div className="min-h-screen">
			<PageHeader
				width="wide"
				title="Activity"
				description="Monitor playback, server load, and your download progress and history"
				gradientFrom="orange-600/10"
				gradientVia="red-600/10"
				gradientTo="pink-600/10"
			/>

			<div className={`${pageWidthClass("wide")} py-8 space-y-8`}>
				<ActivitySummary
					activity={activity}
					pool={canViewPlayback ? (pool ?? null) : null}
					downloads={downloadSummary}
				/>

				{canViewPlayback && (
					<NowPlayingPanel
						activity={activity}
						isLoading={playback.isLoading}
						isError={playback.isError}
					/>
				)}

				{canViewPlayback && activity && (
					<ServerLoadPanel
						host={activity.host}
						points={activity.loadHistory}
						networkBytesPerSecond={networkOut(activity)}
						playerCount={activity.sessions.length}
					/>
				)}

				<div className="grid grid-cols-1 2xl:grid-cols-3 gap-8 items-start">
					<div className="2xl:col-span-2 2xl:order-1 order-2 min-w-0">
						<ActivityHistory
							canViewPlayback={canViewPlayback}
							statusGroups={statusGroups}
							hasDownloadsInProgress={
								holds.length > 0 ||
								activeDownloads.length > 0 ||
								unlinkedTorrents.length > 0
							}
						/>
					</div>
					<div className="2xl:order-2 order-1 min-w-0">
						<DownloadsInProgress
							holds={holds}
							active={activeDownloads}
							unlinked={unlinkedTorrents}
						/>
					</div>
				</div>
			</div>
		</div>
	);
}
