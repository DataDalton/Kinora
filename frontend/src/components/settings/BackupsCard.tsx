"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { format, parseISO } from "date-fns";
import {
	Archive,
	Download,
	Loader2,
	Plus,
	RotateCcw,
	Trash2,
	Upload,
} from "lucide-react";
import { api } from "@/lib/api";
import { apiErrorMessage } from "@/lib/apiError";
import { formatBytes } from "@/lib/format";
import ConfirmModal from "@/components/ConfirmModal";
import SelectDropdown from "@/components/SelectDropdown";
import {
	BackupDownloadDialog,
	BackupRestoreDialog,
} from "@/components/settings/BackupDialogs";
import { useToast } from "@/components/toast/ToastProvider";

interface StoredBackup {
	name: string;
	size: number;
	created_at: string;
}

interface BackupOverview {
	enabled: boolean;
	keep: number;
	keep_choices: number[];
	folder: string;
	backups: StoredBackup[];
}

const QUERY_KEY = ["admin-backups"];

const backupDate = (backup: StoredBackup) =>
	format(parseISO(backup.created_at), "PPP p");

// Backups in one place. One download, one restore, the daily switch and the stored backups.
export default function BackupsCard() {
	const queryClient = useQueryClient();
	const toast = useToast();
	// The backup a dialog is open for. A null backup means a new download or an uploaded file.
	const [downloading, setDownloading] = useState<{
		backup: StoredBackup | null;
	} | null>(null);
	const [restoring, setRestoring] = useState<{
		backup: StoredBackup | null;
	} | null>(null);
	const [removing, setRemoving] = useState<StoredBackup | null>(null);

	const { data, isPending } = useQuery({
		queryKey: QUERY_KEY,
		queryFn: async () =>
			(await api.get<BackupOverview>("/admin/backups")).data,
	});

	const saveSettings = useMutation({
		mutationFn: async (body: { enabled?: boolean; keep?: number }) =>
			(await api.put<BackupOverview>("/admin/backups/settings", body))
				.data,
		onSuccess: (overview) => queryClient.setQueryData(QUERY_KEY, overview),
		onError: (error) =>
			toast.error(apiErrorMessage(error, "Could not save the setting")),
	});

	const backUpNow = useMutation({
		mutationFn: async () =>
			(await api.post<BackupOverview>("/admin/backups")).data,
		onSuccess: (overview) => {
			queryClient.setQueryData(QUERY_KEY, overview);
			toast.success("Backup saved");
		},
		onError: (error) =>
			toast.error(apiErrorMessage(error, "The backup failed")),
	});

	const remove = useMutation({
		mutationFn: async (name: string) =>
			api.delete(`/admin/backups/${encodeURIComponent(name)}`),
		onSuccess: () => queryClient.invalidateQueries({ queryKey: QUERY_KEY }),
		onError: (error) =>
			toast.error(apiErrorMessage(error, "Could not remove the backup")),
	});

	if (isPending || !data) {
		return (
			<div className="flex justify-center py-6">
				<Loader2 className="w-5 h-5 animate-spin text-primary" />
			</div>
		);
	}

	return (
		<div className="space-y-4">
			<p className="text-sm text-muted-foreground">
				A backup holds everything in Kinora except your media files. The
				downloaded file also restores on a new machine.
			</p>
			<div className="flex flex-wrap gap-2 pb-2">
				<button
					type="button"
					onClick={() => setDownloading({ backup: null })}
					className="flex items-center gap-2 px-4 py-2 bg-primary text-primary-foreground rounded-lg hover:opacity-90 transition text-sm cursor-pointer"
				>
					<Download className="w-4 h-4" />
					Download backup
				</button>
				<button
					type="button"
					onClick={() => setRestoring({ backup: null })}
					className="flex items-center gap-2 px-4 py-2 bg-muted text-foreground rounded-lg hover:opacity-90 transition text-sm cursor-pointer"
				>
					<Upload className="w-4 h-4" />
					Restore
				</button>
			</div>

			<button
				type="button"
				role="switch"
				aria-checked={data.enabled}
				disabled={saveSettings.isPending}
				onClick={() => saveSettings.mutate({ enabled: !data.enabled })}
				className="w-full text-left flex items-center justify-between gap-6 cursor-pointer disabled:cursor-not-allowed"
			>
				<div className="min-w-0">
					<div className="text-sm font-medium">Daily backup</div>
					<p className="text-xs text-muted-foreground mt-0.5">
						Saves a backup on this server every night, in{" "}
						<span className="font-mono break-all">
							{data.folder}
						</span>
						.
					</p>
				</div>
				<span
					className={`relative inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-colors ${
						data.enabled ? "bg-primary" : "bg-muted"
					}`}
				>
					<span
						className={`inline-block h-4 w-4 transform rounded-full bg-white transition-transform ${
							data.enabled ? "translate-x-6" : "translate-x-1"
						}`}
					/>
				</span>
			</button>

			<div className="flex flex-wrap items-center justify-between gap-3">
				<div className="min-w-0">
					<div className="text-sm font-medium">Backups kept</div>
					<p className="text-xs text-muted-foreground mt-0.5">
						The oldest is removed when a new one is saved.
					</p>
				</div>
				<SelectDropdown
					value={data.keep}
					options={data.keep_choices.map((count) => ({
						value: count,
						label: `${count} backups`,
					}))}
					onChange={(keep) => saveSettings.mutate({ keep })}
					disabled={saveSettings.isPending}
					ariaLabel="Backups kept"
					className="w-40 flex items-center justify-between gap-2 px-3 py-2 rounded-lg bg-background border border-border text-sm cursor-pointer disabled:opacity-50"
				/>
			</div>

			<div className="flex items-center justify-between gap-3 pt-1">
				<div className="text-sm font-medium">
					Saved backups ({data.backups.length})
				</div>
				<button
					type="button"
					onClick={() => backUpNow.mutate()}
					disabled={backUpNow.isPending}
					className="flex items-center gap-2 px-3 py-2 bg-muted text-foreground rounded-lg hover:opacity-90 transition text-sm cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
				>
					{backUpNow.isPending ? (
						<Loader2 className="w-4 h-4 animate-spin" />
					) : (
						<Plus className="w-4 h-4" />
					)}
					Back up now
				</button>
			</div>

			{data.backups.length === 0 ? (
				<p className="text-sm text-muted-foreground">
					No backups saved yet.
				</p>
			) : (
				<ul className="divide-y divide-border rounded-lg border border-border">
					{data.backups.map((backup) => (
						<li key={backup.name} className="p-3">
							<div className="flex flex-wrap items-center gap-3">
								<Archive className="w-4 h-4 text-muted-foreground shrink-0" />
								<div className="min-w-0 flex-1">
									<div className="text-sm">
										{backupDate(backup)}
									</div>
									<div className="text-xs text-muted-foreground">
										{formatBytes(backup.size)}
									</div>
								</div>
								<div className="flex items-center gap-1">
									<button
										type="button"
										onClick={() =>
											setDownloading({ backup })
										}
										title="Download"
										aria-label={`Download the backup from ${backupDate(backup)}`}
										className="p-2 rounded-lg hover:bg-muted transition cursor-pointer disabled:opacity-50"
									>
										<Download className="w-4 h-4" />
									</button>
									<button
										type="button"
										onClick={() => setRestoring({ backup })}
										title="Restore"
										aria-label={`Restore the backup from ${backupDate(backup)}`}
										className="p-2 rounded-lg hover:bg-muted transition cursor-pointer"
									>
										<RotateCcw className="w-4 h-4" />
									</button>
									<button
										type="button"
										onClick={() => setRemoving(backup)}
										disabled={remove.isPending}
										title="Remove"
										aria-label={`Remove the backup from ${backupDate(backup)}`}
										className="p-2 rounded-lg hover:bg-muted text-destructive transition cursor-pointer disabled:opacity-50"
									>
										<Trash2 className="w-4 h-4" />
									</button>
								</div>
							</div>
						</li>
					))}
				</ul>
			)}

			{downloading && (
				<BackupDownloadDialog
					name={downloading.backup?.name ?? null}
					onClose={() => setDownloading(null)}
				/>
			)}
			{restoring && (
				<BackupRestoreDialog
					stored={
						restoring.backup && {
							name: restoring.backup.name,
							label: backupDate(restoring.backup),
						}
					}
					onClose={() => setRestoring(null)}
				/>
			)}
			<ConfirmModal
				isOpen={removing !== null}
				title="Remove this backup"
				message={
					removing
						? `The backup from ${backupDate(removing)} is deleted from the server.`
						: ""
				}
				confirmText="Remove"
				variant="danger"
				onConfirm={() => {
					if (removing) remove.mutate(removing.name);
					setRemoving(null);
				}}
				onCancel={() => setRemoving(null)}
			/>
		</div>
	);
}
