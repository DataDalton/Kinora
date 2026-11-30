"use client";

import { useState } from "react";
import Link from "next/link";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
	ListOrdered,
	MousePointerClick,
	Network,
	Rss,
	Search,
	Share2,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { api } from "@/lib/api";
import { useToast } from "@/components/toast/ToastProvider";
import {
	MeshFeatureSwitch,
	MeshFeatures,
	MeshSearchCacheSettings,
} from "@/types/mesh";
import {
	CardHeader,
	MESH_QUERY_KEY,
	SwitchRow,
	cardClass,
	errorDetail,
	inputClass,
	switchColumn,
} from "./meshUtils";

// One switch by the record kind and side it sets. The column comes from the backend's switch list.
interface WorkSwitch {
	kind: string;
	side: "share" | "use";
	label: string;
	summary: string;
	description: string;
	icon: LucideIcon;
}

const WORK_SWITCHES: WorkSwitch[] = [
	{
		kind: "proactive",
		side: "share",
		label: "Split proactive indexing",
		summary: "Splits the month's popular-title searches with members.",
		description:
			"Each title is searched by about one member, and the results reach everyone through release facts.",
		icon: ListOrdered,
	},
	{
		kind: "rss.poll",
		side: "share",
		label: "Split RSS polling",
		summary:
			"Takes turns with members checking the built-in new-upload feeds.",
		description:
			"New releases reach the others right away. When a member falls behind, this instance checks its feed again. Custom and private feeds are never split or named.",
		icon: Rss,
	},
	{
		kind: "search.cache",
		side: "share",
		label: "Share finished searches",
		summary:
			"Tells members which built-in sites this instance searched lately.",
		description:
			"Members get the site, the time and the result count under a digest of the title. The title itself is never sent.",
		icon: Share2,
	},
	{
		kind: "search.cache",
		side: "use",
		label: "Use the search cache",
		summary: "Skips a site a member searched for the same title lately.",
		description:
			"The answer comes from release facts instead. Needs Use release facts in the Sharing tab.",
		icon: Search,
	},
];

// Switches for the work members split between them, and the search cache settings.
export default function MeshWorkCard({
	features,
	switches,
	searchCache,
}: {
	features: MeshFeatures;
	switches: MeshFeatureSwitch[];
	searchCache: MeshSearchCacheSettings;
}) {
	const queryClient = useQueryClient();
	const toast = useToast();
	// The typed cache age while it is being edited, null to show the saved one.
	const [hoursDraft, setHoursDraft] = useState<string | null>(null);
	const hours = hoursDraft ?? String(searchCache.hours);

	const saveMutation = useMutation({
		mutationFn: async (body: MeshFeatures) => {
			await api.put("/mesh/features", body);
		},
		onSuccess: () => {
			queryClient.invalidateQueries({ queryKey: MESH_QUERY_KEY });
		},
		onError: (error: any) => {
			toast.error("Couldn't change the shared work", {
				description: errorDetail(error),
			});
		},
	});

	const cacheMutation = useMutation({
		mutationFn: async (body: { hours: number; manual: boolean }) => {
			await api.put("/mesh/search-cache", body);
		},
		onSuccess: () => {
			queryClient.invalidateQueries({ queryKey: MESH_QUERY_KEY });
			setHoursDraft(null);
		},
		onError: (error: any) => {
			toast.error("Couldn't change the search cache", {
				description: errorDetail(error),
			});
			setHoursDraft(null);
		},
	});

	const saveHours = () => {
		const value = Number(hours);
		if (!Number.isInteger(value) || value === searchCache.hours) {
			setHoursDraft(null);
			return;
		}
		cacheMutation.mutate({ hours: value, manual: searchCache.manual });
	};

	return (
		<div className={cardClass}>
			<CardHeader
				icon={Network}
				title="Shared work"
				intro="Members split work each would otherwise do alone. Only built-in public sites take part, and Kinora does the work itself when a member stops."
			/>

			<div className="grid grid-cols-1 md:grid-cols-2 gap-4">
				{WORK_SWITCHES.map((entry) => {
					const column = switchColumn(
						switches,
						entry.kind,
						entry.side,
					);
					if (!column) return null;
					return (
						<SwitchRow
							key={column}
							checked={features[column]}
							disabled={saveMutation.isPending}
							onToggle={() =>
								saveMutation.mutate({
									...features,
									[column]: !features[column],
								})
							}
							icon={entry.icon}
							label={entry.label}
							summary={entry.summary}
							details={<p>{entry.description}</p>}
						>
							{entry.kind === "proactive" && (
								<Link
									href="/settings?section=indexers"
									className="text-xs text-primary hover:underline"
								>
									Proactive indexing is set in Indexers
								</Link>
							)}
						</SwitchRow>
					);
				})}

				<SwitchRow
					checked={searchCache.manual}
					disabled={cacheMutation.isPending}
					onToggle={() =>
						cacheMutation.mutate({
							hours: searchCache.hours,
							manual: !searchCache.manual,
						})
					}
					icon={MousePointerClick}
					label="Use the cache for interactive searches"
					summary="Lets interactive and single-item searches skip sites too. Off, they always reach every site."
				/>

				<div className="p-3 bg-muted/50 rounded-lg space-y-2">
					<label
						htmlFor="mesh-search-cache-hours"
						className="text-sm font-medium"
					>
						How long a search counts, in hours
					</label>
					<input
						id="mesh-search-cache-hours"
						type="number"
						min={searchCache.min_hours}
						max={searchCache.max_hours}
						value={hours}
						disabled={cacheMutation.isPending}
						onChange={(e) => setHoursDraft(e.target.value)}
						onBlur={saveHours}
						onKeyDown={(e) => {
							if (e.key === "Enter") saveHours();
						}}
						className={`w-24 ${inputClass}`}
					/>
					<div className="text-xs text-muted-foreground">
						A member&apos;s search is reused for this long, from{" "}
						{searchCache.min_hours} to {searchCache.max_hours}{" "}
						hours.
					</div>
				</div>
			</div>
		</div>
	);
}
