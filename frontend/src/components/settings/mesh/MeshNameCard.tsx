"use client";

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Loader2, Save, User } from "lucide-react";
import { api } from "@/lib/api";
import { useToast } from "@/components/toast/ToastProvider";
import { MeshOverview } from "@/types/mesh";
import {
	CardHeader,
	MESH_QUERY_KEY,
	cardClass,
	errorDetail,
	inputClass,
	primaryButtonClass,
} from "./meshUtils";

// The name members of private meshes see for this instance. The settings endpoint takes the
// name and the port together, so the saved port is sent back unchanged.
export default function MeshNameCard({ overview }: { overview: MeshOverview }) {
	const queryClient = useQueryClient();
	const toast = useToast();

	// Null until edited, so refetched values show without copying them into state.
	const [draft, setDraft] = useState<string | null>(null);
	const value = draft ?? overview.display_name ?? "";

	const saveMutation = useMutation({
		mutationFn: async (name: string) => {
			await api.put("/mesh/settings", {
				display_name: name.trim() || null,
				port: overview.port.configured ?? null,
			});
		},
		onSuccess: () => {
			queryClient.invalidateQueries({ queryKey: MESH_QUERY_KEY });
			setDraft(null);
			toast.success("Instance name saved");
		},
		onError: (error: any) => {
			toast.error("Couldn't save the instance name", {
				description: errorDetail(error),
			});
		},
	});

	return (
		<div className={cardClass}>
			<CardHeader
				icon={User}
				title="Instance name"
				intro="The name members of your private meshes see for this instance. The global mesh never sees it."
			/>
			<div className="flex flex-col md:flex-row gap-3">
				<input
					type="text"
					maxLength={64}
					value={value}
					onChange={(e) => setDraft(e.target.value)}
					placeholder="Such as Living room. Left empty, members see a short form of your key."
					className={inputClass}
				/>
				<button
					type="button"
					onClick={() => saveMutation.mutate(value)}
					disabled={draft === null || saveMutation.isPending}
					className={primaryButtonClass}
				>
					{saveMutation.isPending ? (
						<Loader2 className="w-4 h-4 animate-spin" />
					) : (
						<Save className="w-4 h-4" />
					)}
					Save
				</button>
			</div>
		</div>
	);
}
