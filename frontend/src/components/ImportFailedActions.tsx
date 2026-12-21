"use client";

import { useState } from "react";
import Link from "next/link";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ExternalLink, Loader2, RotateCcw } from "lucide-react";
import { api } from "@/lib/api";
import { DOWNLOAD_HISTORY_KEY } from "@/lib/historyStatuses";
import { useToast } from "@/components/toast/ToastProvider";
import { usePermissions } from "@/contexts/PermissionContext";
import { apiErrorMessage } from "@/lib/apiError";

interface ImportFailedActionsProps {
	historyId: number;
	// The item's detail page, from the download history row.
	itemUrl: string | null;
	releaseTitle: string;
	// Off on the item's own page, where manual import is already shown.
	showItemLink?: boolean;
}

// Actions for a download whose files could not be imported. Retry import runs the import
// again, and Manual import opens the item to import files by hand.
export default function ImportFailedActions({
	historyId,
	itemUrl,
	releaseTitle,
	showItemLink = true,
}: ImportFailedActionsProps) {
	const queryClient = useQueryClient();
	const toast = useToast();
	const { hasPermission } = usePermissions();
	const [retried, setRetried] = useState(false);
	const canRetry = hasPermission("system.downloads");

	const mutation = useMutation({
		mutationFn: async () => {
			const res = await api.post(`/history/${historyId}/retry-import`);
			return res.data;
		},
		onSuccess: () => {
			setRetried(true);
			toast.success("Import started again", {
				description: releaseTitle,
			});
			queryClient.invalidateQueries({ queryKey: ["download-history"] });
			queryClient.invalidateQueries({ queryKey: ["history"] });
			queryClient.invalidateQueries({ queryKey: DOWNLOAD_HISTORY_KEY });
		},
		onError: (error: any) => {
			toast.error("Couldn't retry import", {
				description: apiErrorMessage(error, releaseTitle),
				actions: [{ label: "Retry", onClick: () => mutation.mutate() }],
			});
		},
	});

	// The item page, where manual import is available.
	const itemPath = itemUrl;

	return (
		<div className="flex items-center gap-2">
			{canRetry && (
				<button
					onClick={() => mutation.mutate()}
					disabled={mutation.isPending || retried}
					className="flex items-center gap-1 px-2 py-1 text-xs rounded bg-primary text-primary-foreground hover:opacity-90 transition cursor-pointer disabled:opacity-50"
					title="Run the import again for this download"
				>
					{mutation.isPending ? (
						<Loader2 className="w-3.5 h-3.5 animate-spin" />
					) : (
						<RotateCcw className="w-3.5 h-3.5" />
					)}
					{retried ? "Import started" : "Retry import"}
				</button>
			)}
			{showItemLink && itemPath && (
				<Link
					href={itemPath}
					className="flex items-center gap-1 px-2 py-1 text-xs rounded bg-muted hover:bg-muted/80 transition cursor-pointer"
					title="Open the item to import files by hand"
				>
					<ExternalLink className="w-3.5 h-3.5" />
					Manual import
				</Link>
			)}
		</div>
	);
}
