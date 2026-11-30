"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { Download, ArrowRight, ShieldAlert } from "lucide-react";
import { api } from "@/lib/api";
import PageHeader from "@/components/PageHeader";
import BlocklistActions from "@/components/BlocklistActions";
import ImportFailedActions from "@/components/ImportFailedActions";
import TrustBadge from "@/components/TrustBadge";
import { usePermissions } from "@/contexts/PermissionContext";
import { getDownloadStats, listTorrents } from "@/lib/api/downloads";
import { TORRENT_STATE_COLORS } from "@/app/downloads/components/TorrentCard";
import { formatBytes, formatSpeed } from "@/lib/format";
import { DownloadStatusBadge } from "@/components/StatusBadge";
import { groupDownloads, useHistoryStatuses } from "@/lib/historyStatuses";
import { pageWidthClass } from "@/lib/pageLayout";

interface Download {
	id: number;
	media_id: number;
	media_type: string;
	// The item's detail page, from the backend.
	item_url: string | null;
	torrent_hash: string;
	torrent_title: string;
	indexer: string;
	quality: string;
	size: number;
	status: string;
	// Fraction from 0 to 1, as reported by the download client.
	progress: number;
	download_client: string;
	download_mode?: string;
	started_at: string;
	completed_at: string | null;
	error_message: string | null;
	trust_category?: string | null;
	safety_template?: string | null;
}

// An automatic download held while Kinora checks a fresh malware report on it, see mesh holds.
interface HeldDownload {
	id: number;
	info_hash: string;
	media_type: string;
	media_id: number;
	title: string | null;
	reason: string;
	state: "held" | "released" | "blocked" | "expired";
	held_at: string;
	hold_until: string;
	resolved_at: string | null;
}

const HOLD_STATES: Record<
	HeldDownload["state"],
	{ label: string; className: string }
> = {
	held: { label: "held", className: "bg-yellow-100 text-yellow-800" },
	released: { label: "went ahead", className: "bg-green-100 text-green-800" },
	blocked: { label: "blocked", className: "bg-red-100 text-red-800" },
	expired: {
		label: "went ahead with a warning",
		className: "bg-yellow-100 text-yellow-800",
	},
};

// What happened to a held download once it was settled, in plain words.
function holdOutcome(hold: HeldDownload): string {
	if (hold.state === "released")
		return "Kinora's check found no forbidden files, or the report is gone, so the download went ahead.";
	if (hold.state === "blocked")
		return "Kinora's check found forbidden files, so this release was blocked and the next search picks another.";
	if (hold.state === "expired")
		return "The check did not finish in time, so the download went ahead with the malware warning.";
	return hold.reason;
}

export default function ActivityPage() {
	const { hasPermission } = usePermissions();
	const canViewDownloads = hasPermission("system.downloads");

	const { data: downloads, isLoading } = useQuery({
		queryKey: ["download-history"],
		queryFn: async () => {
			try {
				const response = await api.get("/history/", {
					params: { limit: 50 },
				});
				return response.data || [];
			} catch (error) {
				return [];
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

	const formatDate = (dateString: string) => {
		if (!dateString) return "N/A";
		return new Date(dateString).toLocaleString();
	};

	const { data: statusGroups } = useHistoryStatuses();
	const {
		active: activeDownloads,
		completed: completedDownloads,
		failed: failedDownloads,
	} = groupDownloads<Download>(downloads ?? [], statusGroups);

	return (
		<div className="min-h-screen">
			<PageHeader
				width="wide"
				title="Activity"
				description="Monitor your download progress and history"
				gradientFrom="orange-600/10"
				gradientVia="red-600/10"
				gradientTo="pink-600/10"
			/>

			{/* Content Section */}
			<div className={`${pageWidthClass("wide")} py-8`}>
				{canViewDownloads && clientStats?.configured && (
					<Link
						href="/downloads"
						className="flex items-center justify-between bg-card text-card-foreground rounded-lg shadow p-4 mb-6 hover:bg-accent/50 transition"
					>
						<div className="flex items-center gap-4">
							<Download className="w-5 h-5 text-primary" />
							<div className="flex gap-4 text-sm flex-wrap">
								<span>
									<span className="font-semibold">
										{clientStats.counts?.downloading ?? 0}
									</span>{" "}
									downloading
								</span>
								<span>
									<span className="font-semibold">
										{clientStats.counts?.seeding ?? 0}
									</span>{" "}
									seeding
								</span>
								<span className="text-blue-500">
									↓{" "}
									{formatSpeed(
										clientStats.download_speed ?? 0,
									)}
								</span>
								<span className="text-emerald-500">
									↑{" "}
									{formatSpeed(clientStats.upload_speed ?? 0)}
								</span>
							</div>
						</div>
						<span className="flex items-center gap-1 text-sm text-muted-foreground">
							Manage <ArrowRight className="w-4 h-4" />
						</span>
					</Link>
				)}
				{isLoading ? (
					<div className="text-center py-12">Loading activity...</div>
				) : (
					<>
						{holds.length > 0 && (
							<div className="mb-8">
								<h2 className="text-2xl font-bold mb-4">
									Held for a Malware Check (
									{
										holds.filter((h) => h.state === "held")
											.length
									}
									)
								</h2>
								<div className="space-y-3">
									{holds.map((hold) => {
										const style = HOLD_STATES[hold.state];
										return (
											<div
												key={hold.id}
												className="bg-card text-card-foreground rounded-lg shadow p-4"
											>
												<div className="flex justify-between items-start mb-2">
													<div className="flex-1">
														<h3 className="flex items-center gap-2 font-semibold">
															<ShieldAlert className="w-4 h-4 text-primary" />
															{hold.title ??
																hold.info_hash}
														</h3>
														<div className="flex gap-3 text-sm text-muted-foreground mt-1">
															<span className="px-2 py-0.5 bg-muted rounded">
																{
																	hold.media_type
																}
															</span>
															<span>
																Held{" "}
																{formatDate(
																	hold.held_at,
																)}
															</span>
															{hold.state ===
																"held" && (
																<span>
																	At most
																	until{" "}
																	{formatDate(
																		hold.hold_until,
																	)}
																</span>
															)}
														</div>
													</div>
													<span
														className={`px-2 py-1 text-xs rounded ${style.className}`}
													>
														{style.label}
													</span>
												</div>
												<div className="text-xs text-muted-foreground mt-2">
													{holdOutcome(hold)}
												</div>
											</div>
										);
									})}
								</div>
							</div>
						)}
						{activeDownloads.length > 0 && (
							<div className="mb-8">
								<h2 className="text-2xl font-bold mb-4">
									Active Downloads ({activeDownloads.length})
								</h2>
								<div className="space-y-3">
									{activeDownloads.map(
										(download: Download) => (
											<div
												key={download.id}
												className="bg-card text-card-foreground rounded-lg shadow p-4"
											>
												<div className="flex justify-between items-start mb-2">
													<div className="flex-1">
														<h3 className="font-semibold">
															{
																download.torrent_title
															}
														</h3>
														<div className="flex gap-3 text-sm text-muted-foreground mt-1">
															<span className="px-2 py-0.5 bg-muted rounded">
																{
																	download.indexer
																}
															</span>
															<TrustBadge
																trustCategory={
																	download.trust_category
																}
																safetyTemplate={
																	download.safety_template
																}
															/>
															{download.download_mode ===
																"manual" && (
																<span className="px-2 py-0.5 bg-purple-500/20 text-purple-500 rounded">
																	Manual
																</span>
															)}
															<span>
																{
																	download.quality
																}
															</span>
															<span>
																{formatBytes(
																	download.size,
																)}
															</span>
														</div>
													</div>
													<DownloadStatusBadge
														status={download.status}
													/>
												</div>
												<div className="flex items-center gap-4">
													<div className="flex-1 bg-secondary rounded-full h-2">
														<div
															className="bg-primary h-2 rounded-full transition-all"
															style={{
																width: `${(download.progress || 0) * 100}%`,
															}}
														/>
													</div>
													<span className="text-sm font-medium min-w-[4rem] text-right">
														{(
															(download.progress ||
																0) * 100
														).toFixed(1)}
														%
													</span>
												</div>
												<div className="text-xs text-muted-foreground mt-2">
													Started:{" "}
													{formatDate(
														download.started_at,
													)}
												</div>
											</div>
										),
									)}
								</div>
							</div>
						)}

						{unlinkedTorrents.length > 0 && (
							<div className="mb-8">
								<h2 className="text-2xl font-bold mb-1">
									Not Linked to the Library (
									{unlinkedTorrents.length})
								</h2>
								<p className="text-sm text-muted-foreground mb-4">
									Torrents in the download client that no
									movie, show, anime or music item tracks.
									Manage them on the{" "}
									<Link
										href="/downloads"
										className="text-primary hover:underline"
									>
										Downloads
									</Link>{" "}
									page.
								</p>
								<div className="space-y-3">
									{unlinkedTorrents.map((torrent) => (
										<div
											key={torrent.hash}
											className="bg-card text-card-foreground rounded-lg shadow p-4"
										>
											<div className="flex justify-between items-start gap-3 mb-2">
												<div className="flex-1 min-w-0">
													<h3
														className="font-semibold truncate"
														title={torrent.name}
													>
														{torrent.name}
													</h3>
													<div className="flex flex-wrap gap-3 text-sm text-muted-foreground mt-1">
														{torrent.category && (
															<span className="px-2 py-0.5 bg-muted rounded">
																{
																	torrent.category
																}
															</span>
														)}
														<span>
															{formatBytes(
																torrent.size,
															)}
														</span>
													</div>
												</div>
												<span
													className={`px-2 py-0.5 text-xs rounded ${TORRENT_STATE_COLORS[torrent.state] || "bg-muted"}`}
												>
													{torrent.state}
												</span>
											</div>
											<div className="flex items-center gap-4">
												<div className="flex-1 bg-secondary rounded-full h-2">
													<div
														className="bg-primary h-2 rounded-full transition-all"
														style={{
															width: `${(torrent.progress || 0) * 100}%`,
														}}
													/>
												</div>
												<span className="text-sm font-medium min-w-[4rem] text-right">
													{(
														(torrent.progress ||
															0) * 100
													).toFixed(1)}
													%
												</span>
											</div>
											{torrent.added_on && (
												<div className="text-xs text-muted-foreground mt-2">
													Added:{" "}
													{new Date(
														torrent.added_on * 1000,
													).toLocaleString()}
												</div>
											)}
										</div>
									))}
								</div>
							</div>
						)}

						{completedDownloads.length > 0 && (
							<div className="mb-8">
								<h2 className="text-2xl font-bold mb-4">
									Completed ({completedDownloads.length})
								</h2>
								<div className="space-y-2">
									{completedDownloads
										.slice(0, 10)
										.map((download: Download) => (
											<div
												key={download.id}
												className="bg-card text-card-foreground rounded-lg shadow p-4"
											>
												<div className="flex justify-between items-start">
													<div className="flex-1">
														<h3 className="font-semibold text-sm">
															{
																download.torrent_title
															}
														</h3>
														<div className="flex gap-3 text-xs text-muted-foreground mt-1">
															<span className="px-2 py-0.5 bg-muted rounded">
																{
																	download.indexer
																}
															</span>
															<TrustBadge
																trustCategory={
																	download.trust_category
																}
																safetyTemplate={
																	download.safety_template
																}
															/>
															{download.download_mode ===
																"manual" && (
																<span className="px-2 py-0.5 bg-purple-500/20 text-purple-500 rounded">
																	Manual
																</span>
															)}
															<span>
																{
																	download.quality
																}
															</span>
															<span>
																{formatBytes(
																	download.size,
																)}
															</span>
															<span>
																Completed:{" "}
																{formatDate(
																	download.completed_at ||
																		"",
																)}
															</span>
														</div>
													</div>
													<DownloadStatusBadge
														status={download.status}
													/>
												</div>
											</div>
										))}
								</div>
							</div>
						)}

						{failedDownloads.length > 0 && (
							<div className="mb-8">
								<h2 className="text-2xl font-bold mb-4">
									Failed ({failedDownloads.length})
								</h2>
								<div className="space-y-2">
									{failedDownloads.map(
										(download: Download) => (
											<div
												key={download.id}
												className="bg-card text-card-foreground rounded-lg shadow p-4"
											>
												<div className="flex justify-between items-start">
													<div className="flex-1">
														<h3 className="font-semibold text-sm">
															{
																download.torrent_title
															}
														</h3>
														{download.error_message && (
															<p className="text-xs text-destructive mt-1">
																{
																	download.error_message
																}
															</p>
														)}
														<div className="flex gap-3 text-xs text-muted-foreground mt-1">
															<span className="px-2 py-0.5 bg-muted rounded">
																{
																	download.indexer
																}
															</span>
															<TrustBadge
																trustCategory={
																	download.trust_category
																}
																safetyTemplate={
																	download.safety_template
																}
															/>
															{download.download_mode ===
																"manual" && (
																<span className="px-2 py-0.5 bg-purple-500/20 text-purple-500 rounded">
																	Manual
																</span>
															)}
															<span>
																{formatDate(
																	download.started_at,
																)}
															</span>
														</div>
													</div>
													<div className="flex flex-col items-end gap-2">
														<DownloadStatusBadge
															status={
																download.status
															}
														/>
														{download.status ===
															"import_failed" && (
															<ImportFailedActions
																historyId={
																	download.id
																}
																itemUrl={
																	download.item_url
																}
																releaseTitle={
																	download.torrent_title
																}
															/>
														)}
														<BlocklistActions
															mediaType={
																download.media_type
															}
															mediaId={
																download.media_id
															}
															releaseTitle={
																download.torrent_title
															}
														/>
													</div>
												</div>
											</div>
										),
									)}
								</div>
							</div>
						)}

						{downloads &&
							downloads.length === 0 &&
							unlinkedTorrents.length === 0 && (
								<div className="bg-card text-card-foreground rounded-lg shadow p-12 text-center">
									<h2 className="text-2xl font-bold mb-4">
										No Download Activity
									</h2>
									<p className="text-muted-foreground">
										Downloads will appear here once you
										start adding media to your library
									</p>
								</div>
							)}
					</>
				)}
			</div>
		</div>
	);
}
