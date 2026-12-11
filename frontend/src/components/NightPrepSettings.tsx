"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Layers, Loader2, Trash2 } from "lucide-react";
import BackgroundWorkStatus from "@/components/BackgroundWorkStatus";
import ConfirmModal from "@/components/ConfirmModal";
import { apiErrorMessage } from "@/lib/apiError";
import {
	getNightPrep,
	NIGHT_PREP_QUERY_KEY,
	removeNightPrepCopies,
	saveNightPrep,
	type NightPrepCopy,
	type NightPrepStatus,
	type NightPrepUpdate,
} from "@/lib/api/computePool";
import { formatBytes, formatDuration } from "@/lib/format";

export interface NightPrepDraft {
	enabled: boolean;
	maxGb: string;
}

// How often the live state and the copies refresh while the card is on screen.
const REFRESH_MS = 10_000;
const GIB = 1024 ** 3;

const INPUT_CLASS =
	"w-full px-3 py-2 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm";

export function draftFrom(status: NightPrepStatus): NightPrepDraft {
	return {
		enabled: status.enabled,
		maxGb: String(Math.round((status.maxBytes / GIB) * 10) / 10),
	};
}

export function draftChanges(
	draft: NightPrepDraft,
	status: NightPrepStatus,
): NightPrepUpdate | null {
	const maxGb = Number(draft.maxGb);
	if (!Number.isFinite(maxGb) || maxGb < 1) return null;
	const change: NightPrepUpdate = {};
	if (draft.enabled !== status.enabled) change.enabled = draft.enabled;
	if (Math.abs(maxGb * GIB - status.maxBytes) >= GIB / 20)
		change.maxGb = maxGb;
	return Object.keys(change).length ? change : null;
}

function copyLine(copy: NightPrepCopy): string {
	if (copy.status === "failed")
		return `${copy.fileName}, failed. ${copy.error ?? ""}`.trim();
	const parts = [copy.fileName, formatBytes(copy.sizeBytes)];
	if (copy.height) parts.push(`${copy.height}p`);
	if (copy.machine) parts.push(`made on ${copy.machine}`);
	if (copy.seconds)
		parts.push(`in ${formatDuration(Math.round(copy.seconds))}`);
	parts.push(copy.lastUsedAt ? "played" : "not played yet");
	return parts.join(", ");
}

// Prepared copies, their switch and disk cap, what the server runs now, and what it has made.
export default function NightPrepSettings({ canEdit }: { canEdit: boolean }) {
	const queryClient = useQueryClient();
	const queryKey = [NIGHT_PREP_QUERY_KEY];
	const [draft, setDraft] = useState<NightPrepDraft | null>(null);
	const [draftSource, setDraftSource] = useState<NightPrepStatus | null>(
		null,
	);
	const [error, setError] = useState<string | null>(null);
	const [saved, setSaved] = useState(false);
	const [confirmRemove, setConfirmRemove] = useState(false);
	const { data: status, isError } = useQuery({
		queryKey,
		queryFn: getNightPrep,
		refetchInterval: REFRESH_MS,
		retry: false,
	});
	if (status && status !== draftSource) {
		const changedSettings =
			!draftSource ||
			draftSource.enabled !== status.enabled ||
			draftSource.maxBytes !== status.maxBytes;
		setDraftSource(status);
		if (changedSettings) setDraft(draftFrom(status));
	}

	const save = useMutation({
		mutationFn: saveNightPrep,
		onSuccess: () => {
			setError(null);
			setSaved(true);
			setTimeout(() => setSaved(false), 3000);
			queryClient.invalidateQueries({ queryKey });
		},
		onError: (err: unknown) => {
			setSaved(false);
			setError(apiErrorMessage(err, "Failed to save prepared copies"));
		},
	});
	const remove = useMutation({
		mutationFn: removeNightPrepCopies,
		onSuccess: () => {
			setConfirmRemove(false);
			queryClient.invalidateQueries({ queryKey });
		},
		onError: (err: unknown) => {
			setConfirmRemove(false);
			setError(apiErrorMessage(err, "Failed to remove the copies"));
		},
	});

	if (isError) return null;
	const changes = status && draft ? draftChanges(draft, status) : null;

	return (
		<div className="mb-4 p-4 bg-accent/50 rounded-lg border border-border">
			<h3 className="font-semibold mb-1 flex items-center gap-2">
				<Layers className="w-4 h-4" />
				Prepared copies
			</h3>
			<p className="text-sm text-muted-foreground mb-3">
				Makes smaller H.264 copies of large files most devices
				can&apos;t play as they are, so watching away from home rarely
				needs a live conversion. Copies are made whenever the server has
				room, as many at once as it can, and wait while viewers need it.
				Playback uses a copy whenever it fits the device and its quality
				limit, and subtitles still come from the original. It also
				measures how much bitrate each title needs, so conversions use
				fewer bits for cartoons and more for grainy films. Uses the
				compute pool when a machine there is faster.
			</p>
			{!status || !draft ? (
				<Loader2 className="w-5 h-5 animate-spin text-primary" />
			) : (
				<div className="space-y-3">
					<button
						type="button"
						role="switch"
						aria-checked={draft.enabled}
						disabled={!canEdit}
						onClick={() =>
							setDraft({ ...draft, enabled: !draft.enabled })
						}
						className="w-full text-left flex items-center justify-between gap-6 py-4 cursor-pointer"
					>
						<div className="min-w-0">
							<div className="text-sm font-medium">
								Prepare copies automatically
							</div>
							<p className="text-xs text-muted-foreground mt-0.5">
								Off until turned on here.
							</p>
						</div>
						<span
							className={`relative inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-colors ${
								draft.enabled ? "bg-primary" : "bg-muted"
							}`}
						>
							<span
								className={`inline-block h-4 w-4 transform rounded-full bg-white transition-transform ${
									draft.enabled
										? "translate-x-6"
										: "translate-x-1"
								}`}
							/>
						</span>
					</button>
					<div className="flex flex-wrap items-end gap-2">
						<label className="w-28 text-sm">
							<div className="mb-1">Disk space, GB</div>
							<input
								type="number"
								min={1}
								step={1}
								value={draft.maxGb}
								disabled={!canEdit}
								onChange={(event) =>
									setDraft({
										...draft,
										maxGb: event.target.value,
									})
								}
								aria-label="Disk space for copies in GB"
								className={INPUT_CLASS}
							/>
						</label>
						{canEdit && (
							<button
								onClick={() => changes && save.mutate(changes)}
								disabled={!changes || save.isPending}
								className="px-4 py-2 bg-primary text-primary-foreground rounded-lg hover:bg-primary/90 transition flex items-center gap-2 cursor-pointer disabled:cursor-not-allowed"
							>
								{save.isPending && (
									<Loader2 className="w-4 h-4 animate-spin" />
								)}
								Save
							</button>
						)}
						{saved && (
							<span className="text-sm text-green-800 dark:text-green-200 pb-2">
								Saved
							</span>
						)}
					</div>
					{status.enabled ? (
						<BackgroundWorkStatus state={status.background} />
					) : (
						<p className="text-sm">Prepared copies are off.</p>
					)}
					<dl className="grid grid-cols-2 gap-2 text-sm max-w-md">
						<dt className="text-muted-foreground">Copies ready</dt>
						<dd>
							{status.ready}
							{status.failed > 0 && `, ${status.failed} failed`}
						</dd>
						<dt className="text-muted-foreground">Space used</dt>
						<dd>
							{formatBytes(status.usedBytes)} of{" "}
							{formatBytes(status.maxBytes)}
						</dd>
						<dt className="text-muted-foreground">Copies played</dt>
						<dd>{status.played}</dd>
						<dt className="text-muted-foreground">
							Titles measured
						</dt>
						<dd>{status.measured}</dd>
						<dt className="text-muted-foreground">Making now</dt>
						<dd>
							{status.inProgress.length
								? status.inProgress
										.map(
											(item) =>
												`${Math.round(item.fraction * 100)}%`,
										)
										.join(", ")
								: "Nothing"}
						</dd>
						<dt className="text-muted-foreground">Last pass</dt>
						<dd>
							{status.lastRun
								? new Date(
										status.lastRun.timestamp,
									).toLocaleString()
								: "No pass has run yet"}
						</dd>
					</dl>
					{status.copies.length > 0 && (
						<div>
							<div className="text-sm font-medium mb-1">
								Latest copies
							</div>
							<ul className="text-sm space-y-1">
								{status.copies.map((copy) => (
									<li key={copy.fileId} className="break-all">
										{copyLine(copy)}
									</li>
								))}
							</ul>
						</div>
					)}
					{canEdit && status.ready > 0 && (
						<button
							onClick={() => setConfirmRemove(true)}
							className="px-4 py-2 bg-secondary text-secondary-foreground rounded-lg hover:bg-secondary/80 transition flex items-center gap-2 cursor-pointer disabled:cursor-not-allowed"
						>
							<Trash2 className="w-4 h-4" />
							Remove all copies
						</button>
					)}
				</div>
			)}
			{error && <p className="text-sm text-destructive mt-2">{error}</p>}
			<ConfirmModal
				isOpen={confirmRemove}
				title="Remove all copies"
				message="Every prepared copy is deleted from the stream cache. Copies being played stay until their playback ends. The originals are not touched."
				confirmText="Remove"
				variant="danger"
				onConfirm={() => remove.mutate()}
				onCancel={() => setConfirmRemove(false)}
			/>
		</div>
	);
}
