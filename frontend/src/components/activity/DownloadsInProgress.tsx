"use client";

import Link from "next/link";
import { Download, Link2Off, ShieldAlert } from "lucide-react";
import TrustBadge from "@/components/TrustBadge";
import { DownloadStatusBadge } from "@/components/StatusBadge";
import { TORRENT_STATE_COLORS } from "@/app/downloads/components/TorrentCard";
import { formatBytes } from "@/lib/format";
import type { Torrent } from "@/types/downloads";
import { formatDate, type DownloadRow, type HeldDownload } from "./types";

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

function ProgressBar({ fraction }: { fraction: number }) {
	return (
		<div className="flex items-center gap-4">
			<div className="flex-1 bg-secondary rounded-full h-2">
				<div
					className="bg-primary h-2 rounded-full transition-all"
					style={{ width: `${(fraction || 0) * 100}%` }}
				/>
			</div>
			<span className="text-sm font-medium min-w-[4rem] text-right">
				{((fraction || 0) * 100).toFixed(1)}%
			</span>
		</div>
	);
}

function SectionTitle({
	icon: Icon,
	title,
	count,
	className,
}: {
	icon: typeof Download;
	title: string;
	count: number;
	className: string;
}) {
	return (
		<h3 className="text-lg font-semibold mb-3 flex items-center gap-2">
			<span className={`p-2 rounded-lg ${className}`}>
				<Icon className="w-4 h-4" />
			</span>
			{title} ({count})
		</h3>
	);
}

// Downloads still under way: malware holds, active downloads and torrents no item tracks.
export default function DownloadsInProgress({
	holds,
	active,
	unlinked,
}: {
	holds: HeldDownload[];
	active: DownloadRow[];
	unlinked: Torrent[];
}) {
	return (
		<div className="space-y-6">
			{holds.length > 0 && (
				<div>
					<SectionTitle
						icon={ShieldAlert}
						title="Held for a Malware Check"
						count={holds.filter((h) => h.state === "held").length}
						className="bg-yellow-500/20 text-yellow-500"
					/>
					<div className="space-y-3">
						{holds.map((hold) => {
							const style = HOLD_STATES[hold.state];
							return (
								<div
									key={hold.id}
									className="bg-card text-card-foreground rounded-lg shadow border border-border p-4"
								>
									<div className="flex justify-between items-start gap-3 mb-2">
										<div className="flex-1 min-w-0">
											<h4 className="flex items-center gap-2 font-semibold">
												<ShieldAlert className="w-4 h-4 text-primary shrink-0" />
												<span className="truncate">
													{hold.title ??
														hold.info_hash}
												</span>
											</h4>
											<div className="flex flex-wrap gap-3 text-sm text-muted-foreground mt-1">
												<span className="px-2 py-0.5 bg-muted rounded">
													{hold.media_type}
												</span>
												<span>
													Held{" "}
													{formatDate(hold.held_at)}
												</span>
												{hold.state === "held" && (
													<span>
														At most until{" "}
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

			<div>
				<SectionTitle
					icon={Download}
					title="Active Downloads"
					count={active.length}
					className="bg-blue-500/20 text-blue-500"
				/>
				{active.length === 0 ? (
					<div className="bg-card text-card-foreground rounded-lg shadow border border-border p-4 text-sm text-muted-foreground">
						Nothing is downloading right now.
					</div>
				) : (
					<div className="space-y-3">
						{active.map((download) => (
							<div
								key={download.id}
								className="bg-card text-card-foreground rounded-lg shadow border border-border p-4"
							>
								<div className="flex justify-between items-start gap-3 mb-2">
									<div className="flex-1 min-w-0">
										<h4
											className="font-semibold truncate"
											title={download.torrent_title}
										>
											{download.torrent_title}
										</h4>
										<div className="flex flex-wrap gap-3 text-sm text-muted-foreground mt-1">
											<span className="px-2 py-0.5 bg-muted rounded">
												{download.indexer}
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
											<span>{download.quality}</span>
											<span>
												{formatBytes(download.size)}
											</span>
										</div>
									</div>
									<DownloadStatusBadge
										status={download.status}
									/>
								</div>
								<ProgressBar fraction={download.progress} />
								<div className="text-xs text-muted-foreground mt-2">
									Started: {formatDate(download.started_at)}
								</div>
							</div>
						))}
					</div>
				)}
			</div>

			{unlinked.length > 0 && (
				<div>
					<SectionTitle
						icon={Link2Off}
						title="Not Linked to the Library"
						count={unlinked.length}
						className="bg-muted text-muted-foreground"
					/>
					<p className="text-sm text-muted-foreground mb-3">
						Torrents in the download client that no movie, show,
						anime or music item tracks. Manage them on the{" "}
						<Link
							href="/downloads"
							className="text-primary hover:underline"
						>
							Downloads
						</Link>{" "}
						page.
					</p>
					<div className="space-y-3">
						{unlinked.map((torrent) => (
							<div
								key={torrent.hash}
								className="bg-card text-card-foreground rounded-lg shadow border border-border p-4"
							>
								<div className="flex justify-between items-start gap-3 mb-2">
									<div className="flex-1 min-w-0">
										<h4
											className="font-semibold truncate"
											title={torrent.name}
										>
											{torrent.name}
										</h4>
										<div className="flex flex-wrap gap-3 text-sm text-muted-foreground mt-1">
											{torrent.category && (
												<span className="px-2 py-0.5 bg-muted rounded">
													{torrent.category}
												</span>
											)}
											<span>
												{formatBytes(torrent.size)}
											</span>
										</div>
									</div>
									<span
										className={`px-2 py-0.5 text-xs rounded ${TORRENT_STATE_COLORS[torrent.state] || "bg-muted"}`}
									>
										{torrent.state}
									</span>
								</div>
								<ProgressBar fraction={torrent.progress} />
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
		</div>
	);
}
