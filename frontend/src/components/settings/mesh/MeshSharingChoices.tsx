"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Lock } from "lucide-react";
import { api } from "@/lib/api";
import { useToast } from "@/components/toast/ToastProvider";
import { MeshSharingChoices as MeshSharingData } from "@/types/mesh";
import { MESH_QUERY_KEY, errorDetail } from "./meshUtils";

type Choice = boolean | null;

// Three buttons for one choice, following the global setting, sharing, or not sharing.
function ChoiceButtons({
	value,
	globalValue,
	disabled,
	onChange,
	use = false,
}: {
	value: Choice;
	globalValue: boolean;
	disabled: boolean;
	onChange: (value: Choice) => void;
	use?: boolean;
}) {
	const on = use ? "used" : "shared";
	const off = use ? "not used" : "not shared";
	const options: { value: Choice; label: string }[] = [
		{
			value: null,
			label: `Follow global (${globalValue ? on : off})`,
		},
		{ value: true, label: use ? "Use" : "Share" },
		{ value: false, label: use ? "Do not use" : "Do not share" },
	];
	return (
		<div className="flex flex-wrap gap-1">
			{options.map((option) => (
				<button
					key={String(option.value)}
					type="button"
					disabled={disabled}
					onClick={() => onChange(option.value)}
					className={`px-2 py-1 text-xs rounded transition cursor-pointer disabled:opacity-50 ${
						value === option.value
							? "bg-primary text-primary-foreground"
							: "bg-muted hover:bg-muted/80"
					}`}
				>
					{option.label}
				</button>
			))}
		</div>
	);
}

// This mesh's own sharing choices for each record kind and indexer, over the global ones.
export default function MeshSharingChoices({ meshId }: { meshId: number }) {
	const queryClient = useQueryClient();
	const toast = useToast();
	const key = [...MESH_QUERY_KEY, "sharing", meshId];

	const { data, isLoading } = useQuery({
		queryKey: key,
		queryFn: async () => {
			const response = await api.get(`/mesh/meshes/${meshId}/sharing`);
			return response.data as MeshSharingData;
		},
	});

	const saveMutation = useMutation({
		mutationFn: async (body: {
			kinds?: Record<string, Choice>;
			indexers?: Record<string, Choice>;
		}) => {
			await api.put(`/mesh/meshes/${meshId}/sharing`, {
				kinds: body.kinds ?? {},
				indexers: body.indexers ?? {},
			});
		},
		onSuccess: () => {
			queryClient.invalidateQueries({ queryKey: MESH_QUERY_KEY });
		},
		onError: (error: any) => {
			toast.error("Couldn't change sharing for this mesh", {
				description: errorDetail(error),
			});
		},
	});

	return (
		<div>
			<div className="text-sm font-medium mb-1">Sharing in this mesh</div>
			<p className="text-xs text-muted-foreground mb-2">
				Choices here apply to this mesh only. Follow global uses the
				switches in the other tabs.
			</p>
			{isLoading || !data ? (
				<div className="text-sm text-muted-foreground">
					Loading sharing choices...
				</div>
			) : (
				<div className="space-y-2">
					{data.kinds.map((entry) => (
						<div
							key={entry.kind}
							className="flex flex-wrap items-center justify-between gap-2 p-3 bg-muted/50 rounded-lg"
						>
							<span className="text-sm">{entry.label}</span>
							<ChoiceButtons
								value={entry.override}
								globalValue={entry.global}
								disabled={saveMutation.isPending}
								use={entry.use_only}
								onChange={(value) =>
									saveMutation.mutate({
										kinds: { [entry.kind]: value },
									})
								}
							/>
						</div>
					))}
					{data.indexers.map((entry) =>
						entry.locked ? (
							<div
								key={entry.indexer}
								className="flex flex-wrap items-center justify-between gap-2 p-3 bg-muted/50 rounded-lg opacity-50"
							>
								<span className="text-sm">{entry.indexer}</span>
								<span className="flex items-center gap-1 text-xs text-muted-foreground">
									<Lock className="w-3 h-3" />
									Private tracker, never shared
								</span>
							</div>
						) : (
							<div
								key={entry.indexer}
								className="flex flex-wrap items-center justify-between gap-2 p-3 bg-muted/50 rounded-lg"
							>
								<span className="text-sm">
									{entry.indexer}
									<span className="text-xs text-muted-foreground">
										{entry.kind === "custom"
											? ", custom indexer"
											: ", built in"}
									</span>
								</span>
								<ChoiceButtons
									value={entry.override}
									globalValue={entry.global}
									disabled={saveMutation.isPending}
									onChange={(value) =>
										saveMutation.mutate({
											indexers: {
												[entry.indexer]: value,
											},
										})
									}
								/>
							</div>
						),
					)}
				</div>
			)}
		</div>
	);
}
