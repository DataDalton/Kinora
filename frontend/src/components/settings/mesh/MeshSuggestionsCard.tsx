"use client";

import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
	AlertTriangle,
	Award,
	Lightbulb,
	ShieldCheck,
	UserPlus,
} from "lucide-react";
import { api } from "@/lib/api";
import { useToast } from "@/components/toast/ToastProvider";
import { MeshReleaseHint, MeshReputationEntry } from "@/types/mesh";
import {
	CardHeader,
	MESH_QUERY_KEY,
	MESH_SLOW_REFRESH_MS,
	cardClass,
	errorDetail,
	smallButtonClass,
} from "./meshUtils";

// The library page of the item a hint is about.
export function hintItemPath(hint: MeshReleaseHint): string {
	const base = { movie: "movies", show: "shows", anime: "anime" }[
		hint.media_type
	];
	return `/${base}/${hint.media_id}`;
}

// The season and episode a hint is about, as S01E02, a season pack as S01 pack, or nothing for a movie.
export function hintEpisodeLabel(hint: MeshReleaseHint): string {
	if (hint.season === null) return "";
	const pad = (value: number) => String(value).padStart(2, "0");
	if (hint.episode === null) {
		const count = hint.episodes
			? `, ${hint.episodes} episode${hint.episodes === 1 ? "" : "s"}`
			: "";
		return `S${pad(hint.season)} pack${count}`;
	}
	return `S${pad(hint.season)}E${pad(hint.episode)}`;
}

// The text of one reputation, with the torrent and member counts it rests on.
export function reputationText(entry: MeshReputationEntry): string {
	const who =
		entry.kind === "uploader"
			? `Uploader ${entry.name}${entry.site ? ` on ${entry.site}` : ""}`
			: `Release group ${entry.name}`;
	const members = `${entry.members} member${entry.members === 1 ? "" : "s"}`;
	if (entry.level === "good") {
		return `${who} has a good mesh reputation, ${entry.good} good torrent${entry.good === 1 ? "" : "s"} reported by ${members}`;
	}
	if (entry.malware_confirmed) {
		return `${who} has a bad mesh reputation. Kinora's check confirmed a malware report about one of its torrents`;
	}
	return `${who} has a bad mesh reputation, ${entry.bad} bad torrent${entry.bad === 1 ? "" : "s"} reported by ${members}`;
}

// Adds a uploader to the Trusted uploaders list under the name its site shows. Only on the user's click.
export function useAddTrustedUploader() {
	const queryClient = useQueryClient();
	const toast = useToast();
	return useMutation({
		mutationFn: async (entry: MeshReputationEntry) => {
			await api.post("/trusted-uploaders/", {
				display_name: entry.name,
				leetx_name: entry.site === "1337x" ? entry.name : null,
				ext_name: entry.site === "ext.to" ? entry.name : null,
				enabled: true,
			});
		},
		onSuccess: (_data, entry) => {
			toast.success(`Added ${entry.name} to Trusted uploaders`);
			queryClient.invalidateQueries({ queryKey: ["trusted-uploaders"] });
			queryClient.invalidateQueries({ queryKey: MESH_QUERY_KEY });
		},
		onError: (error: any) => {
			toast.error("Couldn't add the uploader", {
				description: errorDetail(error),
			});
		},
	});
}

// Uploader reputation and better-release hints from what members reported. Both only suggest.
export default function MeshSuggestionsCard({
	meshEnabled,
}: {
	meshEnabled: boolean;
}) {
	const addMutation = useAddTrustedUploader();

	const { data: ratings } = useQuery({
		queryKey: [...MESH_QUERY_KEY, "reputation"],
		queryFn: async () => {
			const response = await api.get("/mesh/reputation");
			return response.data as MeshReputationEntry[];
		},
		refetchInterval: MESH_SLOW_REFRESH_MS,
		refetchOnWindowFocus: true,
		enabled: meshEnabled,
	});

	const { data: hints } = useQuery({
		queryKey: [...MESH_QUERY_KEY, "hints"],
		queryFn: async () => {
			const response = await api.get("/mesh/hints");
			return response.data as MeshReleaseHint[];
		},
		refetchInterval: MESH_SLOW_REFRESH_MS,
		refetchOnWindowFocus: true,
		enabled: meshEnabled,
	});

	return (
		<div className={cardClass}>
			<CardHeader
				icon={Lightbulb}
				title="Suggestions from the mesh"
				intro="From what members reported. Use uploader reputation and Use better-release hints in the Sharing tab turn each list on."
			/>

			<div>
				<div className="flex items-center gap-2 text-sm font-medium mb-2">
					<Award className="w-4 h-4 text-muted-foreground" />
					Uploader reputation
				</div>
				{!ratings || ratings.length === 0 ? (
					<div className="text-xs text-muted-foreground">
						No uploader or release group has enough reports from
						members yet.
					</div>
				) : (
					<div className="space-y-2">
						{ratings.map((entry) => (
							<div
								key={`${entry.kind}-${entry.site}-${entry.name}`}
								className="flex flex-wrap items-center justify-between gap-2 p-3 bg-muted/50 rounded-lg"
							>
								<span
									className={`flex items-center gap-2 text-sm ${
										entry.level === "bad"
											? "text-destructive"
											: ""
									}`}
								>
									{entry.level === "good" ? (
										<ShieldCheck className="w-4 h-4" />
									) : (
										<AlertTriangle className="w-4 h-4" />
									)}
									{reputationText(entry)}
								</span>
								{entry.trusted ? (
									<span className="text-xs text-muted-foreground">
										On Trusted uploaders
									</span>
								) : (
									entry.can_add && (
										<button
											type="button"
											className={smallButtonClass}
											disabled={addMutation.isPending}
											onClick={() =>
												addMutation.mutate(entry)
											}
										>
											<UserPlus className="w-3 h-3" />
											Add to Trusted uploaders
										</button>
									)
								)}
							</div>
						))}
					</div>
				)}
			</div>

			<div>
				<div className="flex items-center gap-2 text-sm font-medium mb-2">
					<Lightbulb className="w-4 h-4 text-muted-foreground" />
					Better releases members have
				</div>
				{!hints || hints.length === 0 ? (
					<div className="text-xs text-muted-foreground">
						No member has a release that scores higher than a file
						in the library.
					</div>
				) : (
					<div className="space-y-2">
						{hints.map((hint) => (
							<div
								key={`${hint.media_type}-${hint.media_id}-${hint.info_hash}`}
								className="flex flex-wrap items-center justify-between gap-2 p-3 bg-muted/50 rounded-lg"
							>
								<div className="min-w-0">
									<div className="text-sm font-medium">
										{hint.item_title}
										{hintEpisodeLabel(hint)
											? ` ${hintEpisodeLabel(hint)}`
											: ""}
									</div>
									<div className="text-xs text-muted-foreground break-all">
										{hint.release_title}
									</div>
									<div className="text-xs text-muted-foreground">
										{hint.release_quality || "Unknown"} in
										place of{" "}
										{hint.current_quality ||
											"the current file"}
										, score {hint.score} against{" "}
										{hint.current_score}, from{" "}
										{hint.members} members
									</div>
								</div>
								<Link
									href={hintItemPath(hint)}
									className={smallButtonClass}
								>
									Open
								</Link>
							</div>
						))}
					</div>
				)}
			</div>
		</div>
	);
}
