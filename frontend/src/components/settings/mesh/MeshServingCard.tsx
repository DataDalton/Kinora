"use client";

import { useQuery } from "@tanstack/react-query";
import {
	ArrowDownToLine,
	ArrowUpFromLine,
	Radio,
	TrendingUp,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { api } from "@/lib/api";
import { MeshServingState, MeshTransfer } from "@/types/mesh";
import { CardHeader, MESH_REFRESH_MS, cardClass } from "./meshUtils";
import { formatSpeed, relativeTime } from "@/lib/format";
import { SERVING_QUERY_KEY } from "./MeshSeedHelpCard";

function transferTitle(entry: MeshTransfer): string {
	return entry.title || `Torrent ${entry.info_hash.slice(0, 8)}`;
}

function memberName(entry: MeshTransfer): string {
	return entry.name || `Instance ${entry.public_key.slice(0, 8)}`;
}

function TransferList({
	icon: Icon,
	label,
	empty,
	entries,
	waiting,
}: {
	icon: LucideIcon;
	label: string;
	empty: string;
	entries: MeshTransfer[];
	waiting: string;
}) {
	return (
		<div className="p-3 bg-muted/50 rounded-lg space-y-2">
			<div className="flex items-center gap-2 text-sm font-medium">
				<Icon className="w-4 h-4 text-muted-foreground" />
				{label}
			</div>
			{entries.length === 0 ? (
				<div className="text-xs text-muted-foreground">{empty}</div>
			) : (
				entries.map((entry) => (
					<div
						key={`${entry.info_hash}-${entry.public_key}`}
						className="text-xs"
					>
						<div className="font-medium break-words">
							{transferTitle(entry)}
						</div>
						<div className="text-muted-foreground">
							{memberName(entry)},{" "}
							{entry.bps > 0 ? formatSpeed(entry.bps) : waiting}
						</div>
					</div>
				))
			)}
		</div>
	);
}

// Who downloads from whom between this instance and its members right now, and the raised upload slots.
export default function MeshServingCard({
	meshEnabled,
}: {
	meshEnabled: boolean;
}) {
	const { data: serving } = useQuery({
		queryKey: SERVING_QUERY_KEY,
		queryFn: async () => {
			const response = await api.get("/mesh/serving");
			return response.data as MeshServingState;
		},
		refetchInterval: MESH_REFRESH_MS,
	});

	const raised = serving?.raised ?? [];
	const torrents = raised.filter((entry) => entry.subject !== "prefs");
	const slots = raised.find((entry) => entry.subject === "prefs");

	return (
		<div className={cardClass}>
			<CardHeader
				icon={Radio}
				title="Right now"
				status={
					!meshEnabled
						? "off"
						: (serving?.uploading?.length ?? 0) +
									(serving?.downloading?.length ?? 0) >
							  0
							? "active"
							: "waiting"
				}
				intro="Downloads between this instance and members right now, through qBittorrent and the VPN."
			/>

			<div className="grid grid-cols-1 md:grid-cols-2 gap-4">
				<TransferList
					icon={ArrowUpFromLine}
					label="Members downloading from me"
					empty="No member is downloading from this instance."
					entries={serving?.uploading ?? []}
					waiting="asked to download"
				/>
				<TransferList
					icon={ArrowDownToLine}
					label="Members I am downloading from"
					empty="No download is getting data from a member."
					entries={serving?.downloading ?? []}
					waiting="connected"
				/>
				<div className="p-3 bg-muted/50 rounded-lg space-y-2 md:col-span-2">
					<div className="flex items-center gap-2 text-sm font-medium">
						<TrendingUp className="w-4 h-4 text-muted-foreground" />
						Raised upload slots
					</div>
					{raised.length === 0 ? (
						<div className="text-xs text-muted-foreground">
							Nothing raised. Upload limits and slots are as set
							in qBittorrent.
						</div>
					) : (
						<>
							{slots && (
								<div className="text-xs text-muted-foreground">
									Upload slots per torrent{" "}
									{slots.previous.max_uploads_per_torrent ??
										"unlimited"}{" "}
									raised to{" "}
									{slots.applied.max_uploads_per_torrent ??
										"unlimited"}
									, put back once no member downloads.
								</div>
							)}
							{torrents.map((entry) => (
								<div key={entry.subject} className="text-xs">
									<span className="font-medium break-words">
										{entry.title ||
											`Torrent ${entry.subject.slice(0, 8)}`}
									</span>
									<span className="text-muted-foreground">
										{" "}
										upload limit lifted{" "}
										{relativeTime(entry.raised_at)}
									</span>
								</div>
							))}
						</>
					)}
				</div>
			</div>
		</div>
	);
}
