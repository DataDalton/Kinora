"use client";

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
	ChevronDown,
	ChevronRight,
	Loader2,
	LogIn,
	Plus,
	Users,
} from "lucide-react";
import { api } from "@/lib/api";
import { useToast } from "@/components/toast/ToastProvider";
import { MeshSummary } from "@/types/mesh";
import MeshDetailPanel from "./MeshDetailPanel";
import {
	CardHeader,
	MESH_QUERY_KEY,
	MeshPortProblem,
	MeshStatus,
	StatusBadge,
	cardClass,
	errorDetail,
	inputClass,
} from "./meshUtils";

const actionButtonClass =
	"flex items-center gap-2 px-4 py-2 bg-muted rounded-lg hover:bg-muted/80 disabled:opacity-50 transition cursor-pointer";

// A mesh's state as one of the three badge states, with the specific state as text.
function meshStatus(mesh: MeshSummary): { status: MeshStatus; text: string } {
	if (mesh.leaving) return { status: "waiting", text: "Leaving" };
	if (mesh.pending)
		return {
			status: "waiting",
			text: mesh.join_error ? "Join failed" : "Joining",
		};
	if (mesh.key_ended) return { status: "off", text: "Key ended" };
	return { status: "active", text: "Member" };
}

// Creating and joining meshes, and the list of meshes this instance belongs to.
export default function MeshListCard({
	meshes,
	globalOn,
	portProblem,
	onNeedPort,
}: {
	meshes: MeshSummary[];
	globalOn: boolean;
	portProblem: MeshPortProblem | null;
	onNeedPort: () => void;
}) {
	const queryClient = useQueryClient();
	const toast = useToast();
	// Other nodes connect to the mesh port, so creating or joining a mesh waits until it works.
	// Returns whether the action may go ahead.
	const portReady = () => {
		if (!portProblem) return true;
		toast.error(portProblem.title, {
			description: portProblem.text,
		});
		onNeedPort();
		return false;
	};
	const [newName, setNewName] = useState("");
	const [joinCode, setJoinCode] = useState("");
	const [expandedId, setExpandedId] = useState<number | null>(null);

	const refresh = () =>
		queryClient.invalidateQueries({ queryKey: MESH_QUERY_KEY });

	const createMutation = useMutation({
		mutationFn: async (name: string) => {
			const response = await api.post("/mesh/meshes", { name });
			return response.data.id as number;
		},
		onSuccess: (id) => {
			setNewName("");
			setExpandedId(id);
			refresh();
			toast.success("Mesh created");
		},
		onError: (error: any) => {
			toast.error("Couldn't create the mesh", {
				description: errorDetail(error),
			});
		},
	});

	const joinMutation = useMutation({
		mutationFn: async (code: string) => {
			const response = await api.post("/mesh/join", { code });
			return response.data.id as number;
		},
		onSuccess: (id) => {
			setJoinCode("");
			setExpandedId(id);
			refresh();
			toast.success("Joining the mesh", {
				description:
					"Joining finishes once the mesh node reaches the inviting instance.",
			});
		},
		onError: (error: any) => {
			toast.error("Couldn't join the mesh", {
				description: errorDetail(error),
			});
		},
	});

	return (
		<div className={cardClass}>
			<CardHeader
				icon={Users}
				title="Private meshes"
				intro="Private meshes of instances that know each other. Creating or joining one starts the mesh."
			/>

			<div className="grid grid-cols-1 md:grid-cols-2 gap-4">
				<div>
					<label className="block text-sm font-medium mb-1">
						Create a mesh
					</label>
					<div className="flex items-center gap-2">
						<input
							type="text"
							maxLength={100}
							value={newName}
							onChange={(e) => setNewName(e.target.value)}
							onKeyDown={(e) => {
								if (
									e.key === "Enter" &&
									newName.trim() &&
									portReady()
								) {
									createMutation.mutate(newName.trim());
								}
							}}
							placeholder="Mesh name"
							className={`flex-1 ${inputClass}`}
						/>
						<button
							type="button"
							onClick={() =>
								portReady() &&
								createMutation.mutate(newName.trim())
							}
							disabled={
								!newName.trim() || createMutation.isPending
							}
							className={actionButtonClass}
						>
							{createMutation.isPending ? (
								<Loader2 className="w-4 h-4 animate-spin" />
							) : (
								<Plus className="w-4 h-4" />
							)}
							Create
						</button>
					</div>
				</div>
				<div>
					<label className="block text-sm font-medium mb-1">
						Join a mesh
					</label>
					<div className="flex items-center gap-2">
						<input
							type="text"
							value={joinCode}
							onChange={(e) => setJoinCode(e.target.value)}
							placeholder="Paste an invite code"
							className={`flex-1 font-mono ${inputClass}`}
						/>
						<button
							type="button"
							onClick={() =>
								portReady() &&
								joinMutation.mutate(joinCode.trim())
							}
							disabled={
								!joinCode.trim() || joinMutation.isPending
							}
							className={actionButtonClass}
						>
							{joinMutation.isPending ? (
								<Loader2 className="w-4 h-4 animate-spin" />
							) : (
								<LogIn className="w-4 h-4" />
							)}
							Join
						</button>
					</div>
				</div>
			</div>

			{meshes.length === 0 ? (
				<p className="text-sm text-muted-foreground">
					No mesh yet. Create one and invite others, or join with a
					code from a mesh admin.
				</p>
			) : (
				<div className="space-y-2">
					{meshes.map((mesh) => {
						const expanded = expandedId === mesh.id;
						return (
							<div
								key={mesh.id}
								className="border border-border rounded-lg p-3"
							>
								<button
									type="button"
									onClick={() =>
										setExpandedId(expanded ? null : mesh.id)
									}
									className="w-full flex items-center justify-between gap-4 text-left cursor-pointer"
								>
									<div className="flex flex-wrap items-center gap-2 min-w-0">
										{expanded ? (
											<ChevronDown className="w-4 h-4" />
										) : (
											<ChevronRight className="w-4 h-4" />
										)}
										<span className="font-medium">
											{mesh.name}
										</span>
										<StatusBadge
											status={meshStatus(mesh).status}
											label={meshStatus(mesh).text}
										/>
										{mesh.is_admin && (
											<span className="px-2 py-0.5 rounded-full text-xs bg-primary/20 text-primary">
												Admin
											</span>
										)}
										{mesh.is_owner && (
											<span className="px-2 py-0.5 rounded-full text-xs bg-primary/20 text-primary">
												Owner
											</span>
										)}
										{mesh.is_coowner && (
											<span className="px-2 py-0.5 rounded-full text-xs bg-primary/20 text-primary">
												Co-owner
											</span>
										)}
									</div>
									<span className="text-xs text-muted-foreground">
										{mesh.online_count} of{" "}
										{mesh.member_count} online
									</span>
								</button>
								{mesh.pending &&
									mesh.join_error &&
									!expanded && (
										<p className="text-xs text-destructive mt-2">
											{mesh.join_error}
										</p>
									)}
								{mesh.key_ended &&
									!mesh.leaving &&
									!expanded && (
										<p className="text-xs text-destructive mt-2">
											This key no longer belongs to the
											mesh. Leave it, or ask for a new
											invite.
										</p>
									)}
								{mesh.leaving && !expanded && (
									<p className="text-xs text-muted-foreground mt-2">
										Leaving once the request to forget this
										instance reaches a member.
									</p>
								)}
								{expanded && (
									<div className="mt-3">
										<MeshDetailPanel
											mesh={mesh}
											stopsMesh={
												meshes.length === 1 && !globalOn
											}
										/>
									</div>
								)}
							</div>
						);
					})}
				</div>
			)}
		</div>
	);
}
