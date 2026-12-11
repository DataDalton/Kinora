"use client";

import { Globe, MonitorSmartphone, PlayCircle, User } from "lucide-react";
import { formatDuration } from "@/lib/format";
import { formatTimecode } from "@/lib/playback/time";
import type { PlaybackHistoryEntry } from "@/lib/playbackActivity";
import {
	codecName,
	methodClass,
	methodTitle,
	viewerName,
} from "@/components/NowPlayingPanel";

export const END_REASONS: Record<string, string> = {
	viewer: "Stopped by the viewer",
	limit: "Ended by the profile's watch limits",
	admin: "Stopped by an administrator",
	expired: "Player closed",
};

export function conversionLine(entry: PlaybackHistoryEntry): string | null {
	const decision = entry.details.decision ?? {};
	const source = entry.details.video;
	if (decision.videoAction !== "convert") return null;
	const from = [
		codecName(source?.codec),
		source?.height ? `${source.height}p` : null,
	]
		.filter(Boolean)
		.join(" ");
	const height = decision.targetHeight as number | null | undefined;
	const to = [
		codecName(decision.videoCodec as string | null | undefined),
		height ? `${height}p` : null,
	]
		.filter(Boolean)
		.join(" ");
	return `${from} to ${to}`;
}

function timeOfDay(value: string | null): string {
	return value
		? new Date(value).toLocaleTimeString([], {
				hour: "2-digit",
				minute: "2-digit",
			})
		: "";
}

// One finished play session in the Activity history.
export function PlaybackHistoryRow({ entry }: { entry: PlaybackHistoryEntry }) {
	const conversion = conversionLine(entry);
	return (
		<div className="flex items-start gap-3 p-4">
			<span className="p-2 rounded-lg bg-purple-500/20 text-purple-500 shrink-0">
				<PlayCircle className="w-4 h-4" />
			</span>
			<div className="flex-1 min-w-0">
				<div className="flex flex-wrap justify-between items-start gap-x-3 gap-y-1">
					<div className="max-w-full">
						<h3 className="font-semibold text-sm truncate">
							{entry.title ?? "Unknown item"}
						</h3>
						{entry.subtitle && (
							<p className="text-xs text-muted-foreground truncate">
								{entry.subtitle}
							</p>
						)}
					</div>
					<div className="flex items-center gap-2 shrink-0">
						<span className="px-2 py-1 text-xs rounded bg-muted">
							{END_REASONS[entry.endReason ?? ""] ?? "Ended"}
						</span>
						<span
							className="text-xs text-muted-foreground"
							title={
								entry.startedAt
									? new Date(entry.startedAt).toLocaleString()
									: undefined
							}
						>
							{timeOfDay(entry.startedAt)}
						</span>
					</div>
				</div>
				<div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground mt-1">
					<span className="flex items-center gap-1">
						<User className="w-3 h-3" />
						{viewerName(
							entry.username,
							entry.profileName,
							"Deleted account",
						)}
					</span>
					{entry.deviceName && (
						<span className="flex items-center gap-1">
							<MonitorSmartphone className="w-3 h-3" />
							{entry.deviceName}
						</span>
					)}
					{entry.remote && (
						<span className="flex items-center gap-1">
							<Globe className="w-3 h-3" />
							Remote
						</span>
					)}
					<span
						className={`px-2 py-0.5 rounded ${methodClass(entry.method)}`}
					>
						{methodTitle(entry.method)}
					</span>
					{conversion && <span>{conversion}</span>}
					{entry.watchedSeconds !== null && (
						<span>
							Open for {formatDuration(entry.watchedSeconds)}
						</span>
					)}
					{entry.lastPosition !== null && (
						<span>
							Reached {formatTimecode(entry.lastPosition)}
							{entry.duration
								? ` of ${formatTimecode(entry.duration)}`
								: ""}
						</span>
					)}
				</div>
				{entry.stopMessage && (
					<p className="text-xs text-muted-foreground mt-1">
						Message: {entry.stopMessage}
					</p>
				)}
			</div>
		</div>
	);
}
