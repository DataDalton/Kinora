"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
	Copy,
	Gauge,
	Link2,
	Loader2,
	LogOut,
	Plus,
	Scale,
	ShieldCheck,
	ShieldOff,
	Trash2,
	UserMinus,
} from "lucide-react";
import { api } from "@/lib/api";
import { useToast } from "@/components/toast/ToastProvider";
import ConfirmModal from "@/components/ConfirmModal";
import { MeshDetail, MeshMember, MeshSummary } from "@/types/mesh";
import MeshLeaveDialog from "./MeshLeaveDialog";
import MeshSharingChoices from "./MeshSharingChoices";
import {
	MESH_QUERY_KEY,
	MESH_REFRESH_MS,
	errorDetail,
	inputClass,
	smallButtonClass,
} from "./meshUtils";
import { formatBytes, formatSpeed, parseUtc, relativeTime } from "@/lib/format";

function memberLabel(member: MeshMember): string {
	return member.name || `Instance ${member.public_key.slice(0, 8)}`;
}

// What this instance measured about a member for mesh peers: its download speed, ping and last probe.
function MemberSpeedLine({ member }: { member: MeshMember }) {
	const speed = member.speed;
	const parts: string[] = [];
	if (member.shares_peers) {
		parts.push(
			`Shares ${member.have_count ?? 0} torrent(s) for mesh peers`,
		);
	}
	if (speed?.down_bps) {
		parts.push(`Download speed ${formatSpeed(speed.down_bps)}`);
	}
	if (speed?.ping_ms != null) {
		parts.push(`Ping ${Math.round(speed.ping_ms)} ms`);
	}
	if (speed?.probe_error) {
		parts.push("Last probe got no answer");
	} else if (speed?.probe_bps) {
		parts.push(`Probe ${formatSpeed(speed.probe_bps)}`);
	}
	if (!parts.length) return null;
	return (
		<div className="flex items-center gap-1 text-xs text-muted-foreground mt-1">
			<Gauge className="w-3 h-3" />
			{parts.join(", ")}
		</div>
	);
}

// The fairness balance with a member, what it serves, and its transfers right now. The balance only orders who is served first.
function MemberBalanceLine({ member }: { member: MeshMember }) {
	const parts: string[] = [];
	if (member.serves) {
		parts.push(
			member.reseeds
				? "Lets members download from it and re-adds library releases"
				: "Lets members download from it",
		);
	}
	const balance = member.fairness;
	if (balance && (balance.uploaded || balance.downloaded)) {
		parts.push(
			`You uploaded ${formatBytes(balance.uploaded)} to it and downloaded ${formatBytes(balance.downloaded)} from it`,
		);
	}
	if (member.live?.up) {
		parts.push(`Downloading from you at ${formatSpeed(member.live.up)}`);
	}
	if (member.live?.down) {
		parts.push(`Sending to you at ${formatSpeed(member.live.down)}`);
	}
	if (!parts.length) return null;
	return (
		<div className="flex items-center gap-1 text-xs text-muted-foreground mt-1">
			<Scale className="w-3 h-3" />
			{parts.join(", ")}
		</div>
	);
}

// Members, invites and leaving for one mesh, shown when its row is expanded.
export default function MeshDetailPanel({
	mesh,
	stopsMesh = false,
}: {
	mesh: MeshSummary;
	// True when leaving this mesh stops the mesh, shown in the leave dialog.
	stopsMesh?: boolean;
}) {
	const queryClient = useQueryClient();
	const toast = useToast();
	const detailKey = [...MESH_QUERY_KEY, "detail", mesh.id];

	const [expiresHours, setExpiresHours] = useState("48");
	const [maxUses, setMaxUses] = useState("1");
	const [inviteCode, setInviteCode] = useState<string | null>(null);
	const [removing, setRemoving] = useState<MeshMember | null>(null);
	const [confirmLeave, setConfirmLeave] = useState(false);

	const { data: detail, isLoading } = useQuery({
		queryKey: detailKey,
		queryFn: async () => {
			const response = await api.get(`/mesh/meshes/${mesh.id}`);
			return response.data as MeshDetail;
		},
		refetchInterval: MESH_REFRESH_MS,
	});

	const refresh = () =>
		queryClient.invalidateQueries({ queryKey: MESH_QUERY_KEY });

	const inviteMutation = useMutation({
		mutationFn: async (body: {
			expires_hours: number;
			max_uses: number;
		}) => {
			const response = await api.post(
				`/mesh/meshes/${mesh.id}/invites`,
				body,
			);
			return response.data.code as string;
		},
		onSuccess: (code) => {
			setInviteCode(code);
			refresh();
			toast.success("Invite created");
		},
		onError: (error: any) => {
			toast.error("Couldn't create the invite", {
				description: errorDetail(error),
			});
		},
	});

	const revokeInviteMutation = useMutation({
		mutationFn: async (inviteId: number) => {
			await api.delete(`/mesh/meshes/${mesh.id}/invites/${inviteId}`);
		},
		onSuccess: () => {
			refresh();
			toast.success("Invite revoked");
		},
		onError: (error: any) => {
			toast.error("Couldn't revoke the invite", {
				description: errorDetail(error),
			});
		},
	});

	const removeMemberMutation = useMutation({
		mutationFn: async (member: MeshMember) => {
			await api.post(
				`/mesh/meshes/${mesh.id}/members/${encodeURIComponent(member.public_key)}/revoke`,
			);
			return member;
		},
		onSuccess: (member) => {
			setRemoving(null);
			refresh();
			toast.success(`Removed ${memberLabel(member)}`);
		},
		onError: (error: any) => {
			setRemoving(null);
			toast.error("Couldn't remove the member", {
				description: errorDetail(error),
			});
		},
	});

	const coownerMutation = useMutation({
		mutationFn: async (body: { member: MeshMember; active: boolean }) => {
			await api.post(
				`/mesh/meshes/${mesh.id}/members/${encodeURIComponent(body.member.public_key)}/coowner`,
				{ active: body.active },
			);
			return body;
		},
		onSuccess: ({ member, active }) => {
			refresh();
			toast.success(
				member.is_self
					? "Stepped down as co-owner"
					: active
						? `${memberLabel(member)} is now a co-owner`
						: `${memberLabel(member)} is no longer a co-owner`,
			);
		},
		onError: (error: any) => {
			toast.error("Couldn't change the co-owner", {
				description: errorDetail(error),
			});
		},
	});

	const leaveMutation = useMutation({
		mutationFn: async (forget: boolean) => {
			const response = await api.post(`/mesh/meshes/${mesh.id}/leave`, {
				forget,
			});
			return response.data as {
				forget_requested: boolean;
				forget_not_sent: boolean;
			};
		},
		onSuccess: (result) => {
			setConfirmLeave(false);
			refresh();
			if (result.forget_not_sent) {
				toast.warning(`Left ${mesh.name}`, {
					description:
						"The mesh node was not running, so the request to forget this instance did not go out.",
				});
			} else if (result.forget_requested) {
				toast.success(`Leaving ${mesh.name}`, {
					description:
						"The mesh is left once the request to forget this instance goes out.",
				});
			} else {
				toast.success(`Left ${mesh.name}`);
			}
		},
		onError: (error: any) => {
			setConfirmLeave(false);
			toast.error("Couldn't leave the mesh", {
				description: errorDetail(error),
			});
		},
	});

	const createInvite = () => {
		const hours = Number(expiresHours);
		const uses = Number(maxUses);
		if (!Number.isInteger(hours) || hours < 1 || hours > 720) {
			toast.error("Set the expiry from 1 to 720 hours");
			return;
		}
		if (!Number.isInteger(uses) || uses < 1 || uses > 50) {
			toast.error("Set the uses from 1 to 50");
			return;
		}
		inviteMutation.mutate({ expires_hours: hours, max_uses: uses });
	};

	const copyInvite = async () => {
		if (!inviteCode) return;
		try {
			await navigator.clipboard.writeText(inviteCode);
			toast.success("Invite code copied");
		} catch {
			toast.error("Couldn't copy the invite code");
		}
	};

	const members = (detail?.members ?? []).filter((m) => !m.revoked);
	const invites = detail?.invites ?? [];
	const selfIsOwner = !!detail?.self_is_owner;
	const needUpdate = detail?.members_need_update ?? 0;

	return (
		<div className="space-y-4 pt-3 border-t border-border">
			{mesh.pending && (
				<div className="bg-amber-500/10 text-amber-600 rounded-lg p-4 text-sm">
					<div className="font-medium">Waiting to join</div>
					<div className="text-xs mt-1">
						{mesh.join_error ||
							"Contacting the instance that made the invite."}
					</div>
				</div>
			)}

			{mesh.key_ended && !mesh.leaving && (
				<div className="bg-destructive/10 text-destructive rounded-lg p-4 text-sm">
					This key no longer belongs to the mesh. Leave it, or ask for
					a new invite.
				</div>
			)}
			{mesh.leaving && (
				<div className="bg-amber-500/10 text-amber-600 rounded-lg p-4 text-sm">
					Leaving once the request to forget this instance reaches a
					member.
				</div>
			)}
			{needUpdate > 0 && (
				<div className="bg-amber-500/10 text-amber-600 rounded-lg p-4 text-sm">
					{needUpdate === 1
						? "1 member needs"
						: `${needUpdate} members need`}{" "}
					to update Kinora to keep syncing.
				</div>
			)}

			<div>
				<div className="text-sm font-medium mb-2">Members</div>
				{isLoading ? (
					<div className="text-sm text-muted-foreground">
						Loading members...
					</div>
				) : members.length === 0 ? (
					<div className="text-sm text-muted-foreground">
						No members yet
					</div>
				) : (
					<div className="space-y-2">
						{members.map((member) => {
							const canRemove =
								mesh.is_admin &&
								!member.is_owner &&
								!member.is_self;
							return (
								<div
									key={member.public_key}
									className="flex items-center justify-between gap-2 p-3 bg-muted/50 rounded-lg"
								>
									<div className="min-w-0">
										<div className="flex flex-wrap items-center gap-2 text-sm">
											<span
												className={`w-2 h-2 rounded-full ${
													member.online
														? "bg-green-500"
														: "bg-gray-500"
												}`}
												title={
													member.online
														? "Online"
														: "Offline"
												}
											/>
											<span className="font-medium">
												{memberLabel(member)}
											</span>
											{member.is_owner && (
												<span className="px-2 py-0.5 rounded-full text-xs bg-primary/20 text-primary">
													Owner
												</span>
											)}
											{member.is_coowner && (
												<span className="px-2 py-0.5 rounded-full text-xs bg-primary/20 text-primary">
													Co-owner
												</span>
											)}
											{member.is_admin &&
												!member.is_owner &&
												!member.is_coowner && (
													<span className="px-2 py-0.5 rounded-full text-xs bg-primary/20 text-primary">
														Admin
													</span>
												)}
											{member.is_self && (
												<span className="px-2 py-0.5 rounded-full text-xs bg-muted text-muted-foreground">
													You
												</span>
											)}
										</div>
										<div className="text-xs text-muted-foreground mt-1">
											{member.online
												? "Online"
												: `Last seen ${relativeTime(member.last_seen_at)}`}
										</div>
										{!member.is_self && (
											<MemberSpeedLine member={member} />
										)}
										{!member.is_self && (
											<MemberBalanceLine
												member={member}
											/>
										)}
									</div>
									<div className="flex flex-wrap items-center gap-2">
										{selfIsOwner &&
											!member.is_self &&
											!member.is_owner && (
												<button
													type="button"
													onClick={() =>
														coownerMutation.mutate({
															member,
															active: !member.is_coowner,
														})
													}
													disabled={
														coownerMutation.isPending
													}
													className={smallButtonClass}
												>
													{member.is_coowner ? (
														<ShieldOff className="w-3.5 h-3.5" />
													) : (
														<ShieldCheck className="w-3.5 h-3.5" />
													)}
													{member.is_coowner
														? "Remove co-owner"
														: "Make co-owner"}
												</button>
											)}
										{member.is_self &&
											member.is_coowner && (
												<button
													type="button"
													onClick={() =>
														coownerMutation.mutate({
															member,
															active: false,
														})
													}
													disabled={
														coownerMutation.isPending
													}
													className={smallButtonClass}
												>
													<ShieldOff className="w-3.5 h-3.5" />
													Step down
												</button>
											)}
										{canRemove && (
											<button
												type="button"
												onClick={() =>
													setRemoving(member)
												}
												className={smallButtonClass}
											>
												<UserMinus className="w-3.5 h-3.5" />
												Remove
											</button>
										)}
									</div>
								</div>
							);
						})}
					</div>
				)}
			</div>

			{mesh.is_admin && !mesh.pending && (
				<div>
					<div className="text-sm font-medium mb-2">Invites</div>
					{invites.length === 0 ? (
						<div className="text-sm text-muted-foreground mb-3">
							No active invites
						</div>
					) : (
						<div className="space-y-2 mb-3">
							{invites.map((invite) => (
								<div
									key={invite.id}
									className="flex items-center justify-between gap-2 p-3 bg-muted/50 rounded-lg text-sm"
								>
									<div className="flex flex-wrap items-center gap-3">
										<span className="flex items-center gap-1">
											<Link2 className="w-3.5 h-3.5 text-muted-foreground" />
											{invite.uses} of {invite.max_uses}{" "}
											used
										</span>
										<span
											className="text-xs text-muted-foreground"
											title={parseUtc(
												invite.expires_at,
											).toLocaleString()}
										>
											Expires{" "}
											{relativeTime(invite.expires_at)}
										</span>
									</div>
									<button
										type="button"
										onClick={() =>
											revokeInviteMutation.mutate(
												invite.id,
											)
										}
										disabled={
											revokeInviteMutation.isPending
										}
										className={smallButtonClass}
									>
										<Trash2 className="w-3.5 h-3.5" />
										Revoke
									</button>
								</div>
							))}
						</div>
					)}

					<div className="flex flex-wrap items-end gap-3">
						<div>
							<label className="block text-xs text-muted-foreground mb-1">
								Expires after (hours)
							</label>
							<input
								type="number"
								min={1}
								max={720}
								value={expiresHours}
								onChange={(e) =>
									setExpiresHours(e.target.value)
								}
								className={`w-32 ${inputClass}`}
							/>
						</div>
						<div>
							<label className="block text-xs text-muted-foreground mb-1">
								Max uses
							</label>
							<input
								type="number"
								min={1}
								max={50}
								value={maxUses}
								onChange={(e) => setMaxUses(e.target.value)}
								className={`w-32 ${inputClass}`}
							/>
						</div>
						<button
							type="button"
							onClick={createInvite}
							disabled={inviteMutation.isPending}
							className="flex items-center gap-2 px-4 py-2 bg-muted rounded-lg hover:bg-muted/80 disabled:opacity-50 transition cursor-pointer"
						>
							{inviteMutation.isPending ? (
								<Loader2 className="w-4 h-4 animate-spin" />
							) : (
								<Plus className="w-4 h-4" />
							)}
							Create invite
						</button>
					</div>

					{inviteCode && (
						<div className="mt-3">
							<label className="block text-xs text-muted-foreground mb-1">
								Send this code to the instance joining. It shows
								only once.
							</label>
							<div className="flex items-center gap-2">
								<input
									type="text"
									readOnly
									value={inviteCode}
									onFocus={(e) => e.target.select()}
									className={`flex-1 font-mono ${inputClass}`}
								/>
								<button
									type="button"
									onClick={copyInvite}
									className="p-1.5 bg-muted rounded hover:bg-muted/80 transition cursor-pointer"
									title="Copy invite code"
								>
									<Copy className="w-3.5 h-3.5" />
								</button>
							</div>
						</div>
					)}
				</div>
			)}

			{!mesh.pending && !mesh.key_ended && (
				<MeshSharingChoices meshId={mesh.id} />
			)}

			<div>
				<button
					type="button"
					onClick={() => setConfirmLeave(true)}
					disabled={leaveMutation.isPending}
					className="flex items-center gap-1 px-2 py-1 text-xs rounded bg-destructive/10 text-destructive hover:bg-destructive/20 transition cursor-pointer disabled:opacity-50"
				>
					<LogOut className="w-3.5 h-3.5" />
					{mesh.pending ? "Cancel joining" : "Leave mesh"}
				</button>
			</div>

			<ConfirmModal
				isOpen={removing !== null}
				title="Remove member"
				message={`Remove ${removing ? memberLabel(removing) : ""} from ${mesh.name}? It stops getting what members share and needs a new invite to return.`}
				confirmText="Remove"
				variant="danger"
				onConfirm={() =>
					removing && removeMemberMutation.mutate(removing)
				}
				onCancel={() => setRemoving(null)}
			/>

			<MeshLeaveDialog
				isOpen={confirmLeave}
				meshName={mesh.name}
				pending={mesh.pending}
				canForget={!mesh.pending && !mesh.key_ended}
				stopsMesh={stopsMesh}
				onConfirm={(forget) => leaveMutation.mutate(forget)}
				onCancel={() => setConfirmLeave(false)}
			/>
		</div>
	);
}
