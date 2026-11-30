"use client";

import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, Lightbulb, Microscope, Search } from "lucide-react";
import { api } from "@/lib/api";
import { MeshReleaseHint } from "@/types/mesh";
import { hintEpisodeLabel } from "@/components/settings/mesh/MeshSuggestionsCard";

// Better releases mesh members have for one library item, each with a button that opens the
// interactive search for it. Shown only when there is a hint. Nothing is downloaded from here.
export default function MeshHintsPanel({
	mediaType,
	mediaId,
	onSearch,
}: {
	mediaType: "movie" | "show" | "anime";
	mediaId: number;
	onSearch: (query: string) => void;
}) {
	const { data: hints } = useQuery({
		queryKey: ["mesh", "hints", mediaType, mediaId],
		queryFn: async () => {
			const response = await api.get("/mesh/hints", {
				params: { media_type: mediaType, media_id: mediaId },
			});
			return response.data as MeshReleaseHint[];
		},
		retry: false,
	});

	if (!hints || hints.length === 0) return null;

	return (
		<div className="bg-muted/30 rounded-lg border border-border p-4 space-y-3">
			<div>
				<div className="flex items-center gap-2 font-medium">
					<Lightbulb className="w-5 h-5 text-primary" />
					Better releases members have
				</div>
				<p className="text-xs text-muted-foreground mt-1">
					These score higher under this item&apos;s profile than the
					file it has. Nothing is downloaded because of them, and the
					profile&apos;s upgrade rules stay in charge.
				</p>
			</div>
			{hints.map((hint) => (
				<div
					key={hint.info_hash}
					className="flex flex-wrap items-center justify-between gap-2 p-3 bg-muted/50 rounded-lg"
				>
					<div className="min-w-0 space-y-1">
						<div className="text-sm font-medium break-all">
							{hintEpisodeLabel(hint)
								? `${hintEpisodeLabel(hint)} `
								: ""}
							{hint.release_title}
						</div>
						<div className="text-xs text-muted-foreground">
							{hint.release_quality || "Unknown"} in place of{" "}
							{hint.current_quality || "the current file"}, score{" "}
							{hint.score} against {hint.current_score}, from{" "}
							{hint.members} members
							{hint.site ? `, listed on ${hint.site}` : ""}
						</div>
						{hint.verified?.verified && (
							<div className="flex items-center gap-1 text-xs text-muted-foreground">
								<Microscope className="w-3.5 h-3.5" />
								Mesh verified: {hint.verified.verified}
							</div>
						)}
						{(hint.verified?.mismatches || []).map((mismatch) => (
							<div
								key={mismatch}
								className="flex items-center gap-1 text-xs text-destructive"
							>
								<AlertTriangle className="w-3.5 h-3.5" />
								{mismatch}
							</div>
						))}
					</div>
					<button
						type="button"
						onClick={() => onSearch(hint.release_title)}
						className="flex items-center gap-1 px-2 py-1 text-xs rounded bg-muted hover:bg-muted/80 transition cursor-pointer disabled:opacity-50"
						title="Open the interactive search for this release, where it can be downloaded like any other"
					>
						<Search className="w-3 h-3" />
						Search for it
					</button>
				</div>
			))}
		</div>
	);
}
