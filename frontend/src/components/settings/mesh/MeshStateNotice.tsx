"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Info, Loader2, PauseCircle, Play } from "lucide-react";
import { api } from "@/lib/api";
import { useToast } from "@/components/toast/ToastProvider";
import { MeshOverview } from "@/types/mesh";
import { MESH_QUERY_KEY, errorDetail, smallButtonClass } from "./meshUtils";

// Pauses or resumes the whole mesh. Meshes and the global switch stay as they are.
export function usePauseMutation() {
	const queryClient = useQueryClient();
	const toast = useToast();
	return useMutation({
		mutationFn: async (paused: boolean) => {
			await api.put("/mesh/pause", { paused });
			return paused;
		},
		onSuccess: (paused) => {
			queryClient.invalidateQueries({ queryKey: MESH_QUERY_KEY });
			toast.success(paused ? "Mesh paused" : "Mesh resumed");
		},
		onError: (error: any) => {
			toast.error("Couldn't change the mesh", {
				description: errorDetail(error),
			});
		},
	});
}

// One line above every tab when the mesh is not running, saying why and how to start it.
export default function MeshStateNotice({
	overview,
	onOpenTab,
}: {
	overview: MeshOverview;
	onOpenTab: (id: string) => void;
}) {
	const pauseMutation = usePauseMutation();

	if (overview.enabled) return null;

	if (overview.paused) {
		return (
			<div className="flex flex-wrap items-center justify-between gap-3 p-3 rounded-lg text-sm bg-yellow-500/10 border border-yellow-500/50">
				<div className="flex items-center gap-2">
					<PauseCircle className="w-4 h-4 text-yellow-500 flex-shrink-0" />
					<span>
						The mesh is paused. Nothing is shared, used or served
						until it resumes.
					</span>
				</div>
				<button
					type="button"
					onClick={() => pauseMutation.mutate(false)}
					disabled={pauseMutation.isPending}
					className={smallButtonClass}
				>
					{pauseMutation.isPending ? (
						<Loader2 className="w-3 h-3 animate-spin" />
					) : (
						<Play className="w-3 h-3" />
					)}
					Resume
				</button>
			</div>
		);
	}

	return (
		<div className="flex items-start gap-2 p-3 rounded-lg text-sm bg-muted/50">
			<Info className="w-4 h-4 text-muted-foreground flex-shrink-0 mt-0.5" />
			<span>
				The mesh starts once this instance creates or joins a mesh in{" "}
				<button
					type="button"
					onClick={() => onOpenTab("meshes")}
					className="text-primary hover:underline cursor-pointer"
				>
					Private meshes
				</button>
				, or joins the global mesh in{" "}
				<button
					type="button"
					onClick={() => onOpenTab("global")}
					className="text-primary hover:underline cursor-pointer"
				>
					Global
				</button>
				. Until then nothing is shared or used.
			</span>
		</div>
	);
}
