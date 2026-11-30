"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Save, TrendingUp } from "lucide-react";
import { api } from "@/lib/api";
import { useToast } from "@/components/toast/ToastProvider";
import {
	CardHeader,
	SwitchRow,
	cardClass,
	errorDetail,
	inputClass,
	primaryButtonClass,
} from "@/components/settings/mesh/meshUtils";
import { relativeTime } from "@/lib/format";

type ListType = "movie" | "show" | "anime" | "artist" | "album" | "track";

interface ProactiveStatus {
	enabled: boolean;
	counts: Record<ListType, number>;
	max_counts: Record<ListType, number>;
	// Every list in display order, with its label and where it comes from.
	lists: { key: ListType; label: string; source: string }[];
	month: string;
	list_built_at: string | null;
	list_error: string | null;
	progress: Record<
		ListType,
		{ listed: number; done: number; searched: number }
	>;
	last_searched_at: string | null;
	// Members splitting the list including this instance, or null without a mesh split.
	mesh_members: number | null;
}

const QUERY_KEY = ["proactive-indexing"];

// Settings and this month's progress for proactive indexing, which searches popular titles ahead of time and never downloads.
export default function ProactiveIndexingCard() {
	const queryClient = useQueryClient();
	const toast = useToast();
	// List sizes being edited, by type. A type without an entry shows its saved size.
	const [drafts, setDrafts] = useState<Partial<Record<ListType, string>>>({});

	const { data } = useQuery({
		queryKey: QUERY_KEY,
		queryFn: async () => {
			const response = await api.get("/proactive-indexing");
			return response.data as ProactiveStatus;
		},
		refetchInterval: 60000,
	});

	const saveMutation = useMutation({
		mutationFn: async (body: {
			enabled: boolean;
			counts: Record<ListType, number>;
		}) => {
			await api.put("/proactive-indexing", body);
		},
		onSuccess: () => {
			queryClient.invalidateQueries({ queryKey: QUERY_KEY });
			setDrafts({});
		},
		onError: (error: any) => {
			toast.error("Couldn't change proactive indexing", {
				description: errorDetail(error),
			});
		},
	});

	if (!data) return null;
	const listTypes = data.lists;

	const shown = (key: ListType) => drafts[key] ?? String(data.counts[key]);
	const parsedCounts = Object.fromEntries(
		listTypes.map((t) => [t.key, Number(shown(t.key)) || 0]),
	) as Record<ListType, number>;
	const changed = listTypes.some(
		(t) => parsedCounts[t.key] !== data.counts[t.key],
	);
	const listed = listTypes.reduce(
		(sum, t) => sum + data.progress[t.key].listed,
		0,
	);
	const done = listTypes.reduce(
		(sum, t) => sum + data.progress[t.key].done,
		0,
	);

	return (
		<div className={cardClass}>
			<CardHeader
				icon={TrendingUp}
				title="Proactive indexing"
				status={
					!data.enabled
						? "off"
						: data.last_searched_at
							? "active"
							: "waiting"
				}
				intro="Each month, search the most popular titles ahead of time, so their releases are already indexed when someone looks for them."
			/>

			<SwitchRow
				checked={data.enabled}
				disabled={saveMutation.isPending}
				onToggle={() =>
					saveMutation.mutate({
						enabled: !data.enabled,
						counts: data.counts,
					})
				}
				label="Index popular titles ahead of time"
				summary={
					data.enabled
						? `${data.month}, ${done} of ${listed} title(s) done` +
							(data.mesh_members
								? `, split across ${data.mesh_members} mesh member(s)`
								: "") +
							(data.last_searched_at
								? `. Last search ${relativeTime(data.last_searched_at)}`
								: "")
						: "Off. Searches only run for items in the library."
				}
				details={
					<p>
						Searches the most popular titles of each type on the
						built-in indexers, a few at a time spread over the whole
						month. It never downloads anything and skips titles
						searched in the last week. Mesh members can split the
						list, set in Settings, Mesh, Shared work.
					</p>
				}
			/>

			<div className="grid grid-cols-2 md:grid-cols-3 gap-4">
				{listTypes.map((entry) => (
					<div
						key={entry.key}
						className="p-3 bg-muted/50 rounded-lg space-y-1"
					>
						<label
							htmlFor={`proactive-${entry.key}`}
							className="text-sm font-medium"
						>
							{entry.label}
						</label>
						<input
							id={`proactive-${entry.key}`}
							type="number"
							min={0}
							max={data.max_counts[entry.key]}
							value={shown(entry.key)}
							onChange={(e) =>
								setDrafts({
									...drafts,
									[entry.key]: e.target.value,
								})
							}
							className={`w-24 ${inputClass}`}
						/>
						<div className="text-xs text-muted-foreground">
							Top titles from {entry.source}, up to{" "}
							{data.max_counts[entry.key]}.{" "}
							{data.progress[entry.key].listed > 0 &&
								`${data.progress[entry.key].done} of ${data.progress[entry.key].listed} done this month.`}
						</div>
					</div>
				))}
			</div>

			{data.list_error && (
				<p className="text-xs text-red-500 break-all">
					Some lists could not be read and are tried again later.{" "}
					{data.list_error}
				</p>
			)}

			{changed && (
				<button
					type="button"
					disabled={saveMutation.isPending}
					onClick={() =>
						saveMutation.mutate({
							enabled: data.enabled,
							counts: parsedCounts,
						})
					}
					className={primaryButtonClass}
				>
					<Save className="w-4 h-4" />
					Save list sizes
				</button>
			)}
		</div>
	);
}
