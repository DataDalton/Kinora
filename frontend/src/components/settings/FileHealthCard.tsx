"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle, Download, HeartPulse, Loader2, X } from "lucide-react";
import ConfirmModal from "@/components/ConfirmModal";
import { useToast } from "@/components/toast/ToastProvider";
import { usePermissions } from "@/contexts/PermissionContext";
import {
	dismissFlaggedFile,
	FILE_HEALTH_QUERY_KEY,
	getFlaggedFiles,
	replaceFlaggedFile,
	type FlaggedFile,
} from "@/lib/api/libraryTieIns";
import { apiErrorMessage } from "@/lib/apiError";

const PERMISSION = "system.downloads";

function plural(count: number, word: string): string {
	return `${count} ${word}${count === 1 ? "" : "s"}`;
}

// "3 sessions with problems, 2 with decode errors and 1 with broken segments".
export function reportSummary(file: FlaggedFile): string {
	const parts: string[] = [];
	if (file.reports.decode)
		parts.push(`${file.reports.decode} with decode errors`);
	if (file.reports.segment)
		parts.push(`${file.reports.segment} with broken segments`);
	if (file.reports.stall) parts.push(`${file.reports.stall} stalled`);
	const last = parts.pop();
	const kinds = parts.length ? `${parts.join(", ")} and ${last}` : last;
	return `${plural(file.countedSessions, "session")} with problems, ${kinds}`;
}

// Files players reported problems with, and the confirmation for a replacement download.
export default function FileHealthCard() {
	const { hasPermission } = usePermissions();
	const allowed = hasPermission(PERMISSION);
	const queryClient = useQueryClient();
	const toast = useToast();
	const [confirming, setConfirming] = useState<FlaggedFile | null>(null);

	const { data, isPending } = useQuery({
		queryKey: FILE_HEALTH_QUERY_KEY,
		queryFn: getFlaggedFiles,
		enabled: allowed,
		refetchInterval: 60_000,
	});
	const refresh = () =>
		queryClient.invalidateQueries({ queryKey: FILE_HEALTH_QUERY_KEY });

	const replace = useMutation({
		mutationFn: (file: FlaggedFile) => replaceFlaggedFile(file.fileId),
		onSuccess: () => {
			toast.success("Searching for a replacement", {
				description:
					"The current file stays until the replacement is imported.",
			});
			void refresh();
		},
		onError: (error: unknown) =>
			toast.error("The replacement could not start", {
				description: apiErrorMessage(error, ""),
			}),
	});
	const dismiss = useMutation({
		mutationFn: (file: FlaggedFile) => dismissFlaggedFile(file.fileId),
		onSuccess: () => void refresh(),
		onError: (error: unknown) =>
			toast.error("The warning could not be dismissed", {
				description: apiErrorMessage(error, ""),
			}),
	});

	if (!allowed) return null;
	const files = data?.files ?? [];

	return (
		<div className="mt-8">
			<h2 className="text-xl font-bold mb-4 flex items-center gap-2">
				<HeartPulse className="w-5 h-5" />
				Playback problems
			</h2>
			{isPending ? (
				<div className="text-center py-8 text-muted-foreground">
					<Loader2 className="w-6 h-6 animate-spin mx-auto" />
				</div>
			) : files.length === 0 ? (
				<div className="bg-card border border-border rounded-lg p-4 flex items-center gap-3 text-muted-foreground">
					<CheckCircle className="w-5 h-5 text-green-500" />
					<span>
						No file has playback problems. A file is listed here
						once players report problems with it in{" "}
						{data?.flagSessions ?? 3} sessions.
					</span>
				</div>
			) : (
				<div className="space-y-3">
					{files.map((file) => (
						<div
							key={file.fileId}
							className="bg-card border border-border rounded-lg p-4 flex flex-wrap items-center justify-between gap-4"
						>
							<div className="min-w-0">
								<p className="font-semibold truncate">
									{file.title}
								</p>
								{file.release?.title && (
									<p className="text-sm text-muted-foreground truncate">
										{file.release.title}
									</p>
								)}
								<p className="text-sm text-muted-foreground">
									{reportSummary(file)}
								</p>
								{file.replacementDownloading && (
									<p className="text-sm text-primary">
										A replacement is downloading
									</p>
								)}
							</div>
							<div className="flex items-center gap-2">
								<button
									type="button"
									onClick={() => setConfirming(file)}
									disabled={
										replace.isPending ||
										file.replacementDownloading
									}
									className="flex items-center gap-2 px-4 py-2 bg-primary text-primary-foreground rounded-lg hover:opacity-90 disabled:opacity-50 transition cursor-pointer"
								>
									<Download className="w-4 h-4" />
									Download a replacement
								</button>
								<button
									type="button"
									onClick={() => dismiss.mutate(file)}
									disabled={dismiss.isPending}
									className="flex items-center gap-2 px-4 py-2 rounded-lg bg-muted text-muted-foreground hover:bg-muted/80 disabled:opacity-50 transition cursor-pointer"
								>
									<X className="w-4 h-4" />
									Dismiss
								</button>
							</div>
						</div>
					))}
				</div>
			)}
			<ConfirmModal
				isOpen={confirming !== null}
				title="Download a replacement"
				message={
					confirming
						? `Blocklist this release of ${confirming.title} and search for another one with the item's profile. The current file stays in the library until the replacement is imported.`
						: ""
				}
				confirmText="Download a replacement"
				variant="warning"
				onConfirm={() => {
					if (confirming) replace.mutate(confirming);
					setConfirming(null);
				}}
				onCancel={() => setConfirming(null)}
			/>
		</div>
	);
}
