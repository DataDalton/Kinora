"use client";

import Link from "next/link";
import {
	ArrowRight,
	Download,
	Server,
	Users,
	Zap,
	type LucideIcon,
} from "lucide-react";
import { formatSpeed } from "@/lib/format";
import type { PlaybackActivity } from "@/lib/playbackActivity";
import type { PoolOverview } from "@/lib/api/computePool";

export type TileAccent =
	| "purple"
	| "orange"
	| "blue"
	| "green"
	| "cyan"
	| "pink"
	| "yellow";

const ACCENTS: Record<TileAccent, { icon: string; bar: string }> = {
	purple: { icon: "bg-purple-500/20 text-purple-500", bar: "bg-purple-500" },
	orange: { icon: "bg-orange-500/20 text-orange-500", bar: "bg-orange-500" },
	blue: { icon: "bg-blue-500/20 text-blue-500", bar: "bg-blue-500" },
	green: {
		icon: "bg-green-500/20 text-green-500",
		bar: "bg-green-500",
	},
	cyan: { icon: "bg-cyan-500/20 text-cyan-500", bar: "bg-cyan-500" },
	pink: { icon: "bg-pink-500/20 text-pink-500", bar: "bg-pink-500" },
	yellow: { icon: "bg-yellow-500/20 text-yellow-500", bar: "bg-yellow-500" },
};

// Tiles fit as many to a row as the width allows, two to a row on a phone.
const TILE_GRID_STYLE = {
	gridTemplateColumns:
		"repeat(auto-fit, minmax(min(calc(50% - 0.5rem), 10rem), 1fr))",
};

function StatTile({
	icon: Icon,
	accent,
	label,
	value,
	detail,
	percent,
}: {
	icon: LucideIcon;
	accent: TileAccent;
	label: string;
	value: string;
	detail: React.ReactNode;
	// Fills a bar under the value when the figure is a share of a whole.
	percent?: number | null;
}) {
	const style = ACCENTS[accent];
	return (
		<div className="bg-card text-card-foreground rounded-lg shadow border border-border p-4 h-full flex flex-col gap-2 min-w-0">
			<div className="flex items-start justify-between gap-2">
				<span className="text-sm text-muted-foreground">{label}</span>
				<span className={`p-2 rounded-lg shrink-0 ${style.icon}`}>
					<Icon className="w-4 h-4" />
				</span>
			</div>
			<div className="text-2xl font-bold truncate">{value}</div>
			{percent !== undefined && (
				<div className="w-full bg-secondary rounded-full h-1">
					<div
						className={`h-1 rounded-full transition-all ${style.bar}`}
						style={{
							width: `${Math.max(0, Math.min(100, percent ?? 0))}%`,
						}}
					/>
				</div>
			)}
			<div className="text-xs text-muted-foreground mt-auto">
				{detail}
			</div>
		</div>
	);
}

export interface DownloadSummary {
	downloading: number;
	seeding: number;
	downloadSpeed: number;
	uploadSpeed: number;
}

// Every play session's bytes sent per second added together, or null before any is measured.
export function networkOut(activity: PlaybackActivity | null): number | null {
	const rates = (activity?.sessions ?? [])
		.map((session) => session.live?.bytesPerSecond)
		.filter((rate): rate is number => rate !== null && rate !== undefined);
	return rates.length ? rates.reduce((sum, rate) => sum + rate, 0) : null;
}

// Live conversions split by the encoder each one runs on.
export function conversionSplit(activity: PlaybackActivity | null): {
	gpu: number;
	cpu: number;
} {
	const sessions = activity?.sessions ?? [];
	return {
		gpu: sessions.filter((session) => session.live?.encoder === "gpu")
			.length,
		cpu: sessions.filter((session) => session.live?.encoder === "cpu")
			.length,
	};
}

// The summary strip at the top of the Activity page. CPU, GPU, memory and network figures
// live in the Server load panel below it. Playback and pool tiles need
// the activity permission, the downloads tile the downloads permission.
export default function ActivitySummary({
	activity,
	pool,
	downloads,
}: {
	activity: PlaybackActivity | null;
	pool: PoolOverview | null;
	downloads: DownloadSummary | null;
}) {
	const tiles: React.ReactNode[] = [];
	if (activity) {
		const sessions = activity.sessions;
		const people = new Set(
			sessions.map((session) => session.user.id ?? session.playSessionId),
		).size;
		const remote = sessions.filter((session) => session.remote).length;
		const split = conversionSplit(activity);
		const host = activity.host;
		tiles.push(
			<StatTile
				key="watching"
				icon={Users}
				accent="purple"
				label="Watching now"
				value={String(people)}
				detail={
					sessions.length === 0
						? "Nothing is playing"
						: `${sessions.length} ${sessions.length === 1 ? "session" : "sessions"}, ${remote} remote`
				}
			/>,
			<StatTile
				key="conversions"
				icon={Zap}
				accent="orange"
				label="Live conversions"
				value={`${host.conversions.active}${host.conversions.limit ? ` of ${host.conversions.limit}` : ""}`}
				detail={`GPU ${split.gpu}, CPU ${split.cpu}`}
			/>,
		);
	}
	if (pool) {
		const online = pool.workers.filter((worker) => worker.online).length;
		tiles.push(
			<StatTile
				key="pool"
				icon={Server}
				accent="yellow"
				label="Pool workers online"
				value={`${online} of ${pool.workers.length}`}
				detail={
					pool.workers.length === 0
						? "No workers paired"
						: pool.relayOnline
							? "Relay online"
							: "Relay offline"
				}
			/>,
		);
	}
	if (downloads) {
		tiles.push(
			<Link
				key="downloads"
				href="/downloads"
				className="block rounded-lg hover:opacity-90 transition"
			>
				<StatTile
					icon={Download}
					accent="blue"
					label="Downloading"
					value={String(downloads.downloading)}
					detail={
						<span className="flex flex-wrap items-center gap-x-3">
							<span>{downloads.seeding} seeding</span>
							<span className="text-blue-500">
								↓ {formatSpeed(downloads.downloadSpeed)}
							</span>
							<span className="text-green-500">
								↑ {formatSpeed(downloads.uploadSpeed)}
							</span>
							<span className="flex items-center gap-1 ml-auto">
								Manage <ArrowRight className="w-3 h-3" />
							</span>
						</span>
					}
				/>
			</Link>,
		);
	}
	if (tiles.length === 0) return null;
	return (
		<div className="grid gap-4" style={TILE_GRID_STYLE}>
			{tiles}
		</div>
	);
}
