"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { format, parseISO } from "date-fns";
import { Loader2, X } from "lucide-react";
import { api } from "@/lib/api";
import { apiErrorMessage } from "@/lib/apiError";
import SelectDropdown from "@/components/SelectDropdown";
import { useToast } from "@/components/toast/ToastProvider";
import { useModalDismiss } from "@/hooks/useModalDismiss";
import CopyLinkField from "@/components/settings/CopyLinkField";
import type { PermissionGroup } from "@/types/permission";

interface PendingInvite {
	id: number;
	note: string | null;
	group_names: string[];
	created_at: string;
	expires_at: string;
	created_by: string | null;
}

interface InviteOverview {
	invites: PendingInvite[];
	hoursChoices: number[];
	defaultHours: number;
}

const QUERY_KEY = ["user-invites"];

function lifetimeLabel(hours: number): string {
	if (hours % 24 !== 0) return `${hours} hours`;
	const days = hours / 24;
	return days === 1 ? "1 day" : `${days} days`;
}

function formatDate(value: string): string {
	return format(parseISO(value), "MMM d, yyyy h:mm a");
}

// Invite links for new accounts. An invite creates one account even while registration is
// closed, in the groups chosen here. The page above holds the button that opens the dialog. The
// list only shows while invites wait to be used.
export default function UserInvitesCard({
	groups,
	dialogOpen,
	onDialogClose,
}: {
	groups: PermissionGroup[];
	dialogOpen: boolean;
	onDialogClose: () => void;
}) {
	const queryClient = useQueryClient();
	const toast = useToast();
	const [groupIds, setGroupIds] = useState<number[]>([]);
	const [hours, setHours] = useState<number | null>(null);
	const [note, setNote] = useState("");
	const [createdPath, setCreatedPath] = useState<string | null>(null);

	const { data } = useQuery<InviteOverview>({
		queryKey: QUERY_KEY,
		queryFn: async () => (await api.get("/users/invites")).data,
	});

	const createInvite = useMutation({
		mutationFn: async () =>
			(
				await api.post("/users/invites", {
					groupIds,
					hours: hours ?? data?.defaultHours,
					note: note.trim() || null,
				})
			).data as { path: string },
		onSuccess: (result) => {
			setCreatedPath(result.path);
			queryClient.invalidateQueries({ queryKey: QUERY_KEY });
		},
		onError: (err) =>
			toast.error(apiErrorMessage(err, "Could not make the invite")),
	});

	const revokeInvite = useMutation({
		mutationFn: async (id: number) => api.delete(`/users/invites/${id}`),
		onSuccess: () => queryClient.invalidateQueries({ queryKey: QUERY_KEY }),
		onError: (err) =>
			toast.error(apiErrorMessage(err, "Could not withdraw the invite")),
	});

	const closeDialog = () => {
		onDialogClose();
		setGroupIds([]);
		setHours(null);
		setNote("");
		setCreatedPath(null);
	};

	const backdropProps = useModalDismiss({
		isOpen: dialogOpen,
		onClose: closeDialog,
		disabled: createInvite.isPending,
	});

	const toggleGroup = (id: number) =>
		setGroupIds((current) =>
			current.includes(id)
				? current.filter((groupId) => groupId !== id)
				: [...current, id],
		);

	const invites = data?.invites ?? [];

	return (
		<>
			{invites.length > 0 && (
				<div className="mt-10">
					<h2 className="mb-6 text-xl font-bold">Pending Invites</h2>
					<div className="bg-card text-card-foreground border border-border rounded-lg overflow-x-auto shadow-sm">
						<table className="stack-table w-full">
							<thead className="bg-muted">
								<tr>
									{[
										"For",
										"Groups",
										"Expires",
										"Invited By",
									].map((heading) => (
										<th
											key={heading}
											className="px-6 py-3 text-left text-xs font-medium uppercase tracking-wider"
										>
											{heading}
										</th>
									))}
									<th className="px-6 py-3 text-right text-xs font-medium uppercase tracking-wider">
										Actions
									</th>
								</tr>
							</thead>
							<tbody className="divide-y divide-border">
								{invites.map((invite) => (
									<tr
										key={invite.id}
										className="hover:bg-muted/30"
									>
										<td className="px-6 py-4 font-medium break-words">
											{invite.note ||
												"Anyone with the link"}
										</td>
										<td className="px-6 py-4">
											<div className="flex flex-wrap gap-1">
												{invite.group_names.map(
													(name) => {
														const group =
															groups.find(
																(entry) =>
																	entry.name ===
																	name,
															);
														return (
															<span
																key={name}
																className="px-2 py-1 rounded-full text-xs font-medium text-white"
																style={{
																	backgroundColor:
																		group?.color ||
																		"#6366F1",
																}}
															>
																{group?.displayName ??
																	name}
															</span>
														);
													},
												)}
												{invite.group_names.length ===
													0 && (
													<span className="text-muted-foreground text-sm">
														Default group
													</span>
												)}
											</div>
										</td>
										<td className="px-6 py-4 whitespace-nowrap text-sm text-muted-foreground">
											{formatDate(invite.expires_at)}
										</td>
										<td className="px-6 py-4 whitespace-nowrap text-sm text-muted-foreground">
											{invite.created_by ??
												"Deleted account"}
										</td>
										<td className="px-6 py-4 whitespace-nowrap text-right text-sm">
											<button
												onClick={() =>
													revokeInvite.mutate(
														invite.id,
													)
												}
												disabled={
													revokeInvite.isPending
												}
												className="px-3 py-1 bg-destructive text-destructive-foreground rounded hover:opacity-90 transition cursor-pointer disabled:opacity-50"
											>
												Withdraw
											</button>
										</td>
									</tr>
								))}
							</tbody>
						</table>
					</div>
				</div>
			)}

			{dialogOpen && (
				<div
					className="fixed inset-0 backdrop-blur-sm bg-background/50 z-50 flex items-center justify-center p-4"
					{...backdropProps}
				>
					<div className="bg-background rounded-lg max-w-md w-full border border-border shadow-2xl p-6 max-h-[90vh] overflow-y-auto">
						<div className="flex items-start justify-between gap-3 mb-4">
							<h2 className="text-2xl font-bold">Invite User</h2>
							<button
								onClick={closeDialog}
								aria-label="Close"
								className="p-1 rounded hover:bg-muted cursor-pointer"
							>
								<X className="w-5 h-5" />
							</button>
						</div>

						{createdPath ? (
							<div className="space-y-4">
								<p className="text-sm">
									Send this link to the person you are
									inviting.
								</p>
								<CopyLinkField path={createdPath} />
								<button
									onClick={closeDialog}
									className="w-full px-6 py-3 bg-muted text-foreground rounded-lg hover:opacity-90 cursor-pointer transition"
								>
									Done
								</button>
							</div>
						) : (
							<div className="space-y-4">
								<p className="text-sm text-muted-foreground">
									Makes a link that creates one account, even
									while registration is closed.
								</p>
								<div>
									<label className="block text-sm font-medium mb-1">
										Note
									</label>
									<input
										type="text"
										value={note}
										maxLength={200}
										onChange={(e) =>
											setNote(e.target.value)
										}
										className="w-full px-4 py-3 border border-border bg-background text-foreground rounded-lg focus:ring-2 focus:ring-primary"
										placeholder="Who the invite is for"
									/>
								</div>
								<div>
									<label className="block text-sm font-medium mb-1">
										Groups
									</label>
									<p className="text-xs text-muted-foreground mb-2">
										None chosen joins the default group.
									</p>
									<div className="space-y-1 max-h-48 overflow-y-auto">
										{groups.map((group) => (
											<label
												key={group.id}
												className="flex items-center gap-2 py-1 text-sm cursor-pointer"
											>
												<input
													type="checkbox"
													checked={groupIds.includes(
														group.id,
													)}
													onChange={() =>
														toggleGroup(group.id)
													}
													className="w-4 h-4 cursor-pointer"
												/>
												{group.displayName}
											</label>
										))}
									</div>
								</div>
								<div>
									<label className="block text-sm font-medium mb-1">
										Link works for
									</label>
									<SelectDropdown
										value={
											hours ?? data?.defaultHours ?? 168
										}
										options={(
											data?.hoursChoices ?? [
												24, 72, 168, 720,
											]
										).map((choice) => ({
											value: choice,
											label: lifetimeLabel(choice),
										}))}
										onChange={(value) =>
											setHours(Number(value))
										}
									/>
								</div>
								<div className="flex gap-3 pt-2">
									<button
										onClick={() => createInvite.mutate()}
										disabled={createInvite.isPending}
										className="flex-1 inline-flex items-center justify-center gap-2 px-6 py-3 bg-primary text-primary-foreground rounded-lg hover:opacity-90 disabled:opacity-50 cursor-pointer transition"
									>
										{createInvite.isPending && (
											<Loader2 className="w-4 h-4 animate-spin" />
										)}
										Make Invite Link
									</button>
									<button
										onClick={closeDialog}
										className="px-6 py-3 bg-muted text-foreground rounded-lg hover:opacity-90 cursor-pointer transition"
									>
										Cancel
									</button>
								</div>
							</div>
						)}
					</div>
				</div>
			)}
		</>
	);
}
