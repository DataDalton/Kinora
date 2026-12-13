"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { format, parseISO } from "date-fns";
import {
	AlertTriangle,
	Archive,
	Download,
	Loader2,
	Plus,
	RotateCcw,
	Trash2,
} from "lucide-react";
import { api } from "@/lib/api";
import { apiErrorMessage } from "@/lib/apiError";
import { formatBytes } from "@/lib/format";
import SelectDropdown from "@/components/SelectDropdown";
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

function saveBlob(data: Blob, filename: string) {
	const url = URL.createObjectURL(data);
	const link = document.createElement("a");
	link.href = url;
	link.download = filename;
	document.body.appendChild(link);
	link.click();
	link.remove();
	URL.revokeObjectURL(url);
}

// The daily backup switch, how many backups are kept, and the stored backups with
// download, restore and remove.
export default function ScheduledBackupsCard() {
	const queryClient = useQueryClient();
	const toast = useToast();
	const [restoreName, setRestoreName] = useState<string | null>(null);
	const [downloadingName, setDownloadingName] = useState<string | null>(null);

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

	const restore = useMutation({
		mutationFn: async (name: string) => {
			const form = new FormData();
			form.append("confirm", "true");
			await api.post(
				`/admin/backups/${encodeURIComponent(name)}/restore`,
				form,
			);
		},
		onSuccess: () => {
			setRestoreName(null);
			toast.success("Database restored. Reload the page to see it.");
		},
		onError: (error) =>
			toast.error(apiErrorMessage(error, "The restore failed")),
	});

	const remove = useMutation({
		mutationFn: async (name: string) =>
			api.delete(`/admin/backups/${encodeURIComponent(name)}`),
		onSuccess: () => queryClient.invalidateQueries({ queryKey: QUERY_KEY }),
		onError: (error) =>
			toast.error(apiErrorMessage(error, "Could not remove the backup")),
	});

	const download = async (name: string) => {
		setDownloadingName(name);
		try {
			const response = await api.get(
				`/admin/backups/${encodeURIComponent(name)}`,
				{ responseType: "blob" },
			);
			saveBlob(response.data, name);
		} catch (error) {
			toast.error(apiErrorMessage(error, "The download failed"));
		} finally {
			setDownloadingName(null);
		}
	};

	if (isPending || !data) {
		return (
			<div className="flex justify-center py-6">
				<Loader2 className="w-5 h-5 animate-spin text-primary" />
			</div>
		);
	}

	return (
		<div className="space-y-4">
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
						Saves the database and settings every night into{" "}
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
					className="flex items-center gap-2 px-3 py-2 bg-primary text-primary-foreground rounded-lg hover:opacity-90 transition text-sm cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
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
										{format(
											parseISO(backup.created_at),
											"PPP p",
										)}
									</div>
									<div className="text-xs text-muted-foreground">
										{formatBytes(backup.size)}
									</div>
								</div>
								<div className="flex items-center gap-1">
									<button
										type="button"
										onClick={() => download(backup.name)}
										disabled={
											downloadingName === backup.name
										}
										title="Download"
										aria-label={`Download the backup from ${backup.created_at}`}
										className="p-2 rounded-lg hover:bg-muted transition cursor-pointer disabled:opacity-50"
									>
										{downloadingName === backup.name ? (
											<Loader2 className="w-4 h-4 animate-spin" />
										) : (
											<Download className="w-4 h-4" />
										)}
									</button>
									<button
										type="button"
										onClick={() =>
											setRestoreName(
												restoreName === backup.name
													? null
													: backup.name,
											)
										}
										title="Restore"
										aria-label={`Restore the backup from ${backup.created_at}`}
										className="p-2 rounded-lg hover:bg-muted transition cursor-pointer"
									>
										<RotateCcw className="w-4 h-4" />
									</button>
									<button
										type="button"
										onClick={() =>
											remove.mutate(backup.name)
										}
										disabled={remove.isPending}
										title="Remove"
										aria-label={`Remove the backup from ${backup.created_at}`}
										className="p-2 rounded-lg hover:bg-muted text-destructive transition cursor-pointer disabled:opacity-50"
									>
										<Trash2 className="w-4 h-4" />
									</button>
								</div>
							</div>
							{restoreName === backup.name && (
								<div className="mt-3 p-3 rounded-lg border border-destructive/40 bg-destructive/10">
									<p className="flex items-start gap-2 text-sm">
										<AlertTriangle className="w-4 h-4 text-destructive shrink-0 mt-0.5" />
										Restoring replaces everything in the
										database with this backup. Changes made
										since it was saved are lost.
									</p>
									<div className="flex flex-wrap gap-2 mt-3">
										<button
											type="button"
											onClick={() =>
												restore.mutate(backup.name)
											}
											disabled={restore.isPending}
											className="flex items-center gap-2 px-4 py-2 bg-destructive text-destructive-foreground rounded-lg hover:opacity-90 transition text-sm cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
										>
											{restore.isPending ? (
												<Loader2 className="w-4 h-4 animate-spin" />
											) : (
												<RotateCcw className="w-4 h-4" />
											)}
											Restore this backup
										</button>
										<button
											type="button"
											onClick={() => setRestoreName(null)}
											disabled={restore.isPending}
											className="px-3 py-2 text-sm text-muted-foreground hover:bg-muted rounded-lg transition cursor-pointer disabled:opacity-50"
										>
											Cancel
										</button>
									</div>
								</div>
							)}
						</li>
					))}
				</ul>
			)}
		</div>
	);
}
