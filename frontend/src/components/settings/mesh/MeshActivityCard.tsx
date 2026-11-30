"use client";

import { useQuery } from "@tanstack/react-query";
import type { LucideIcon } from "lucide-react";
import {
	Activity,
	ArrowDownLeft,
	ArrowUpRight,
	Ban,
	Info,
	ShieldOff,
} from "lucide-react";
import { api } from "@/lib/api";
import { MeshActivityEntry, MeshActivityEvent } from "@/types/mesh";
import {
	CardHeader,
	MESH_QUERY_KEY,
	MESH_REFRESH_MS,
	cardClass,
} from "./meshUtils";
import { parseUtc, relativeTime } from "@/lib/format";

const ACTIVITY_LIMIT = 50;

const EVENT_STYLES: Record<
	MeshActivityEvent,
	{ icon: LucideIcon; iconClass: string; label: string }
> = {
	sent: { icon: ArrowUpRight, iconClass: "text-primary", label: "Sent" },
	received: {
		icon: ArrowDownLeft,
		iconClass: "text-green-500",
		label: "Received",
	},
	kept_private: {
		icon: ShieldOff,
		iconClass: "text-amber-600",
		label: "Kept private",
	},
	rejected: { icon: Ban, iconClass: "text-destructive", label: "Rejected" },
	system: {
		icon: Info,
		iconClass: "text-muted-foreground",
		label: "System",
	},
};

// The most recent things the mesh sent, received, kept private or refused.
export default function MeshActivityCard() {
	const { data: entries, isLoading } = useQuery({
		queryKey: [...MESH_QUERY_KEY, "activity"],
		queryFn: async () => {
			const response = await api.get("/mesh/activity", {
				params: { limit: ACTIVITY_LIMIT },
			});
			return response.data as MeshActivityEntry[];
		},
		refetchInterval: MESH_REFRESH_MS,
	});

	return (
		<div className={cardClass}>
			<CardHeader
				icon={Activity}
				title="Activity"
				intro={`The last ${ACTIVITY_LIMIT} events. Kept private marks something a privacy rule held back.`}
			/>

			{isLoading ? (
				<div className="text-sm text-muted-foreground">
					Loading activity...
				</div>
			) : !entries || entries.length === 0 ? (
				<p className="text-sm text-muted-foreground">
					Nothing yet. Events show here once the mesh node sends or
					receives anything.
				</p>
			) : (
				<div className="space-y-2">
					{entries.map((entry) => {
						const style =
							EVENT_STYLES[entry.event] ?? EVENT_STYLES.system;
						const Icon = style.icon;
						const keptPrivate = entry.event === "kept_private";
						return (
							<div
								key={entry.id}
								className={`flex items-start gap-3 p-3 rounded-lg text-sm ${
									keptPrivate
										? "bg-amber-500/10 border border-amber-500/30"
										: "bg-muted/50"
								}`}
							>
								<Icon
									className={`w-4 h-4 mt-0.5 flex-shrink-0 ${style.iconClass}`}
								/>
								<div className="flex-1 min-w-0">
									<div className="flex flex-wrap items-center gap-2">
										<span className="font-medium">
											{style.label}
										</span>
										{entry.kind && (
											<span className="px-2 py-0.5 rounded-full text-xs bg-muted text-muted-foreground">
												{entry.kind}
											</span>
										)}
										{entry.mesh_name && (
											<span className="text-xs text-muted-foreground">
												{entry.mesh_name}
											</span>
										)}
									</div>
									{entry.detail && (
										<div className="text-xs text-muted-foreground mt-0.5 break-words">
											{entry.detail}
										</div>
									)}
								</div>
								<span
									className="text-xs text-muted-foreground flex-shrink-0"
									title={parseUtc(
										entry.created_at,
									).toLocaleString()}
								>
									{relativeTime(entry.created_at)}
								</span>
							</div>
						);
					})}
				</div>
			)}
		</div>
	);
}
