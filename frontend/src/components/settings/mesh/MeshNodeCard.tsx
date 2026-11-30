"use client";

import { useState, type ReactNode } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
	CheckCircle,
	Info,
	Loader2,
	Network,
	PauseCircle,
	Save,
	XCircle,
} from "lucide-react";
import { api } from "@/lib/api";
import { useToast } from "@/components/toast/ToastProvider";
import { MeshOverview } from "@/types/mesh";
import {
	CardHeader,
	MESH_QUERY_KEY,
	MeshStatus,
	StatusBadge,
	cardClass,
	errorDetail,
	inputClass,
	primaryButtonClass,
	smallButtonClass,
} from "./meshUtils";
import { usePauseMutation } from "./MeshStateNotice";

interface MeshSettingsBody {
	display_name: string | null;
	port: number | null;
}

// Form values while editing. The port stays text so a cleared field does not snap back to a number.
interface NodeDraft {
	port: string;
}

function draftFromOverview(overview: MeshOverview): NodeDraft {
	return {
		port: overview.port.configured ? String(overview.port.configured) : "",
	};
}

// The node's state with the pause button and the mesh port. The settings endpoint takes the
// name and the port together, so the saved instance name is sent back unchanged.
export default function MeshNodeCard({ overview }: { overview: MeshOverview }) {
	const queryClient = useQueryClient();
	const toast = useToast();

	// Null until the form is edited, so refetched values show without copying them into state.
	const [draft, setDraft] = useState<NodeDraft | null>(null);
	const form = draft ?? draftFromOverview(overview);
	const updateForm = (changes: Partial<NodeDraft>) =>
		setDraft({ ...form, ...changes });

	const saveMutation = useMutation({
		mutationFn: async (body: MeshSettingsBody) => {
			await api.put("/mesh/settings", body);
			return body;
		},
		onSuccess: () => {
			queryClient.invalidateQueries({ queryKey: MESH_QUERY_KEY });
			setDraft(null);
			toast.success("Mesh settings saved");
		},
		onError: (error: any) => {
			toast.error("Couldn't save mesh settings", {
				description: errorDetail(error),
			});
		},
	});

	const pauseMutation = usePauseMutation();

	const parsedPort = form.port.trim() ? Number(form.port) : null;
	const portValid =
		parsedPort === null ||
		(Number.isInteger(parsedPort) &&
			parsedPort >= 1 &&
			parsedPort <= 65535);

	const saveForm = () => {
		if (!portValid) {
			toast.error("Enter a port from 1 to 65535");
			return;
		}
		saveMutation.mutate({
			display_name: overview.display_name ?? null,
			port: parsedPort,
		});
	};

	const { node, port } = overview;

	// The run flag comes first. The node keeps its heartbeat while idle, so a fresh heartbeat
	// alone does not mean the mesh runs.
	let nodeLine: { icon: ReactNode; text: string; status: MeshStatus };
	if (overview.paused) {
		nodeLine = {
			status: "paused",
			icon: <PauseCircle className="w-4 h-4 text-yellow-500" />,
			text: "Paused",
		};
	} else if (!overview.enabled) {
		nodeLine = {
			status: "off",
			icon: <Info className="w-4 h-4 text-muted-foreground" />,
			text: "Not running, this instance is in no mesh",
		};
	} else if (node.running && node.host) {
		nodeLine = {
			status: "active",
			icon: <CheckCircle className="w-4 h-4 text-green-500" />,
			text: `Node running, published at ${node.host}:${node.port}`,
		};
	} else if (node.error) {
		nodeLine = {
			status: "waiting",
			icon: <XCircle className="w-4 h-4 text-destructive" />,
			text: node.error,
		};
	} else if (node.running) {
		nodeLine = {
			status: "waiting",
			icon: <CheckCircle className="w-4 h-4 text-green-500" />,
			text: "Node running, address not published yet",
		};
	} else {
		nodeLine = {
			status: "waiting",
			icon: (
				<Loader2 className="w-4 h-4 animate-spin text-muted-foreground" />
			),
			text: "Starting the mesh node",
		};
	}

	return (
		<div className={cardClass}>
			<CardHeader
				icon={Network}
				title="This node"
				status={nodeLine.status}
				statusTitle={nodeLine.text}
				intro="Runs while this instance is in a mesh or the global mesh."
				action={
					overview.enabled && (
						<button
							type="button"
							onClick={() => pauseMutation.mutate(true)}
							disabled={pauseMutation.isPending}
							className={smallButtonClass}
							title="Stops sharing, using and serving until resumed"
						>
							{pauseMutation.isPending ? (
								<Loader2 className="w-3 h-3 animate-spin" />
							) : (
								<PauseCircle className="w-3 h-3" />
							)}
							Pause mesh
						</button>
					)
				}
			/>

			<div className="flex items-center gap-2 text-sm">
				{nodeLine.icon}
				<span>{nodeLine.text}</span>
			</div>

			<div className="grid grid-cols-1 md:grid-cols-2 gap-4">
				<div>
					<label className="flex items-center gap-2 text-sm font-medium mb-1">
						Mesh port
						{port.configured &&
							(port.open ? (
								<StatusBadge status="active" label="Open" />
							) : (
								<StatusBadge
									status="waiting"
									label="Not open"
								/>
							))}
					</label>
					<input
						type="number"
						min={1}
						max={65535}
						value={form.port}
						onChange={(e) => updateForm({ port: e.target.value })}
						placeholder="A forwarded port, such as 51413"
						className={inputClass}
					/>
					<p className="text-xs text-muted-foreground mt-1">
						{port.mode === "automatic"
							? "A second port the VPN forwards, apart from qBittorrent's."
							: "A second forwarded port from the VPN provider, apart from qBittorrent's."}
					</p>
				</div>
			</div>

			<div className="flex items-center gap-3">
				<button
					type="button"
					onClick={saveForm}
					disabled={!draft || saveMutation.isPending}
					className={primaryButtonClass}
				>
					{saveMutation.isPending ? (
						<Loader2 className="w-4 h-4 animate-spin" />
					) : (
						<Save className="w-4 h-4" />
					)}
					Save
				</button>
				{draft && (
					<button
						type="button"
						onClick={() => setDraft(null)}
						className="px-4 py-2 bg-muted rounded-lg hover:bg-muted/80 transition cursor-pointer"
					>
						Discard changes
					</button>
				)}
			</div>
		</div>
	);
}
