"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CloudDownload, Loader2 } from "lucide-react";
import {
	getPreferences,
	updatePreferences,
	PREFERENCES_QUERY_KEY,
} from "@/lib/api/preferences";
import { ARRIVING_QUERY_KEY } from "@/lib/api/libraryTieIns";
import { useToast } from "@/components/toast/ToastProvider";
import { apiErrorMessage } from "@/lib/apiError";

// The account's playback choices that apply on every device.
export default function PlaybackPreferences() {
	const queryClient = useQueryClient();
	const toast = useToast();

	const { data: preferences, isPending: loading } = useQuery({
		queryKey: PREFERENCES_QUERY_KEY,
		queryFn: getPreferences,
		staleTime: Infinity,
	});

	const updateMutation = useMutation({
		mutationFn: (playWhileDownloading: boolean) =>
			updatePreferences({ playWhileDownloading }),
		onSuccess: (updated) => {
			queryClient.setQueryData(PREFERENCES_QUERY_KEY, updated);
			void queryClient.invalidateQueries({
				queryKey: [ARRIVING_QUERY_KEY],
			});
		},
		onError: (err: unknown) => {
			toast.error("Couldn't save playback settings", {
				description: apiErrorMessage(err, ""),
			});
		},
	});

	const enabled = preferences?.playWhileDownloading ?? false;

	return (
		<div className="bg-card border border-border rounded-lg p-6">
			<h2 className="text-2xl font-bold mb-6 flex items-center gap-2">
				<CloudDownload className="w-6 h-6" />
				Playback
			</h2>

			{loading ? (
				<div className="flex items-center justify-center py-8">
					<Loader2 className="w-6 h-6 animate-spin text-primary" />
				</div>
			) : (
				<label className="flex items-center justify-between gap-4 p-3 bg-muted/50 rounded-lg cursor-pointer">
					<div>
						<div className="font-semibold">
							Play while downloading
						</div>
						<div className="text-xs text-muted-foreground">
							{enabled
								? "Watch mode offers to play a release that is still downloading. Kinora then downloads it from start to end and plays it once enough has arrived. It is imported and seeded as usual."
								: "Releases play once they are imported"}
						</div>
					</div>
					<div className="flex items-center gap-2">
						{updateMutation.isPending && (
							<Loader2 className="w-4 h-4 animate-spin text-primary" />
						)}
						{/* The knob is positioned against this wrapper, so nothing else belongs inside it. */}
						<div className="relative inline-flex items-center">
							<input
								type="checkbox"
								checked={enabled}
								disabled={updateMutation.isPending}
								onChange={(e) =>
									updateMutation.mutate(e.target.checked)
								}
								aria-label="Play while downloading"
								className="sr-only peer"
							/>
							<div className="w-11 h-6 bg-gray-200 peer-focus:outline-none peer-focus:ring-4 peer-focus:ring-primary/20 dark:peer-focus:ring-primary/40 rounded-full peer dark:bg-gray-700 peer-checked:after:translate-x-full peer-checked:after:border-white after:content-[''] after:absolute after:top-0.5 after:left-0.5 after:bg-white after:border-gray-300 after:border after:rounded-full after:h-5 after:w-5 after:transition-all dark:border-gray-600 peer-checked:bg-primary"></div>
						</div>
					</div>
				</label>
			)}
		</div>
	);
}
