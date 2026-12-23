"use client";

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
	AlertTriangle,
	KeyRound,
	Loader2,
	RefreshCw,
	ShieldOff,
	XCircle,
} from "lucide-react";
import { api } from "@/lib/api";
import { useToast } from "@/components/toast/ToastProvider";
import ConfirmModal from "@/components/ConfirmModal";
import {
	MeshKeyResult,
	MeshOverview,
	MeshRevokeRetiredResult,
} from "@/types/mesh";
import {
	CardHeader,
	MESH_QUERY_KEY,
	cardClass,
	errorDetail,
} from "./meshUtils";
import { relativeTime } from "@/lib/format";

const actionButtonClass =
	"flex items-center gap-2 px-4 py-2 bg-muted rounded-lg hover:bg-muted/80 disabled:opacity-50 transition cursor-pointer";

// The mesh key card, with rotation, ending a leaked key and ending old keys.
export default function MeshIdentityCard({
	overview,
}: {
	overview: MeshOverview;
}) {
	const queryClient = useQueryClient();
	const toast = useToast();
	const [confirmRotate, setConfirmRotate] = useState(false);
	const [confirmRevoke, setConfirmRevoke] = useState(false);
	const [confirmRetired, setConfirmRetired] = useState(false);

	const refresh = () =>
		queryClient.invalidateQueries({ queryKey: MESH_QUERY_KEY });

	const rotateMutation = useMutation({
		mutationFn: async () => {
			const response = await api.post("/mesh/identity/rotate");
			return response.data as MeshKeyResult;
		},
		onSuccess: (result) => {
			setConfirmRotate(false);
			refresh();
			toast.success("Moved to a new key", {
				description:
					`The change goes to every member of ${result.meshes} mesh(es).` +
					(result.resigned
						? ` ${result.resigned} membership record(s) were signed again with the new key.`
						: "") +
					" Download a new Kinora backup, since older ones hold the old key.",
			});
		},
		onError: (error: any) => {
			setConfirmRotate(false);
			toast.error("Couldn't rotate the key", {
				description: errorDetail(error),
			});
		},
	});

	const revokeMutation = useMutation({
		mutationFn: async () => {
			const response = await api.post("/mesh/identity/revoke", {
				confirm: true,
			});
			return response.data as MeshKeyResult;
		},
		onSuccess: (result) => {
			setConfirmRevoke(false);
			refresh();
			toast.success("Ended the key", {
				description: `It no longer counts in ${result.meshes} mesh(es). Ask for new invites to join again.`,
			});
		},
		onError: (error: any) => {
			setConfirmRevoke(false);
			toast.error("Couldn't end the key", {
				description: errorDetail(error),
			});
		},
	});

	const retiredMutation = useMutation({
		mutationFn: async () => {
			const response = await api.post("/mesh/identity/revoke-retired");
			return response.data as MeshRevokeRetiredResult;
		},
		onSuccess: (result) => {
			setConfirmRetired(false);
			refresh();
			toast.success("Ended the old keys", {
				description: `${result.keys} old key(s) no longer count in ${result.meshes} mesh(es).`,
			});
		},
		onError: (error: any) => {
			setConfirmRetired(false);
			toast.error("Couldn't end the old keys", {
				description: errorDetail(error),
			});
		},
	});

	const hasKey = !!overview.public_key;
	const retired = overview.retired_key;
	const pendingOld = overview.pending_revocations;

	return (
		<div className={cardClass}>
			<CardHeader
				icon={KeyRound}
				title="Mesh key"
				status={hasKey ? "active" : "off"}
				statusTitle={hasKey ? "Key created" : "Key not created yet"}
				intro="Members know this instance by this key, and it signs everything this instance shares."
			/>

			<div className="text-sm space-y-1">
				<div>
					Key{" "}
					{hasKey ? (
						<span className="font-mono">
							{overview.public_key!.slice(0, 16)}
						</span>
					) : (
						"not created yet"
					)}
				</div>
				{retired && (
					<div className="text-xs text-muted-foreground">
						{retired.reason === "rotated" ? "Replaced" : "Ended"}{" "}
						key{" "}
						<span className="font-mono">
							{retired.public_key.slice(0, 16)}
						</span>{" "}
						{relativeTime(retired.retired_at)}, kept only to pass
						the change on to members that missed it.
					</div>
				)}
			</div>

			<p className="text-xs text-muted-foreground">
				A Kinora backup holds this key and its meshes. Download one from
				Database &amp; Backup in Settings.
			</p>

			<div className="flex flex-wrap items-center gap-3">
				<button
					type="button"
					onClick={() => setConfirmRotate(true)}
					disabled={!hasKey || rotateMutation.isPending}
					className={actionButtonClass}
				>
					{rotateMutation.isPending ? (
						<Loader2 className="w-4 h-4 animate-spin" />
					) : (
						<RefreshCw className="w-4 h-4" />
					)}
					Rotate key
				</button>
				<button
					type="button"
					onClick={() => setConfirmRevoke(true)}
					disabled={!hasKey || revokeMutation.isPending}
					className="flex items-center gap-2 px-4 py-2 rounded-lg bg-destructive/10 text-destructive hover:bg-destructive/20 disabled:opacity-50 transition cursor-pointer"
				>
					{revokeMutation.isPending ? (
						<Loader2 className="w-4 h-4 animate-spin" />
					) : (
						<XCircle className="w-4 h-4" />
					)}
					End key
				</button>
				<span className="flex items-center gap-1 text-xs text-muted-foreground">
					<AlertTriangle className="w-3 h-3" />
					End the key only if it leaked. This cannot be undone.
				</span>
			</div>

			{pendingOld > 0 && (
				<div className="flex flex-wrap items-center gap-3">
					<button
						type="button"
						onClick={() => setConfirmRetired(true)}
						disabled={retiredMutation.isPending}
						className={actionButtonClass}
					>
						{retiredMutation.isPending ? (
							<Loader2 className="w-4 h-4 animate-spin" />
						) : (
							<ShieldOff className="w-4 h-4" />
						)}
						End old keys
					</button>
					<span className="text-xs text-muted-foreground">
						For an old key that may have leaked.{" "}
						{pendingOld === 1
							? "1 key this instance rotated away from can be ended"
							: `${pendingOld} keys this instance rotated away from can be ended`}
						, even after the old key was wiped.
					</span>
				</div>
			)}

			<ConfirmModal
				isOpen={confirmRotate}
				title="Rotate the mesh key"
				message="Kinora makes a new key, signs the change with both, and moves every membership and role to it. Download a new Kinora backup afterward, since older ones hold the old key."
				confirmText="Rotate"
				variant="warning"
				onConfirm={() => rotateMutation.mutate()}
				onCancel={() => setConfirmRotate(false)}
			/>

			<ConfirmModal
				isOpen={confirmRevoke}
				title="End the mesh key"
				message="Every mesh learns this key no longer counts, and this instance leaves all of them. It gets a new key and needs new invites to join again."
				confirmText="End key"
				variant="danger"
				onConfirm={() => revokeMutation.mutate()}
				onCancel={() => setConfirmRevoke(false)}
			/>

			<ConfirmModal
				isOpen={confirmRetired}
				title="End old keys"
				message="Every mesh learns that the keys this instance rotated away from no longer count. The current key and every membership stay as they are. Use this for an old key that may have leaked. It works even after the old key was wiped."
				confirmText="End old keys"
				variant="danger"
				onConfirm={() => retiredMutation.mutate()}
				onCancel={() => setConfirmRetired(false)}
			/>
		</div>
	);
}
