"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2, Play, ScanSearch } from "lucide-react";
import BackgroundWorkStatus from "@/components/BackgroundWorkStatus";
import { apiErrorMessage } from "@/lib/apiError";
import { formatDuration } from "@/lib/format";
import {
	getMediaAnalysisStatus,
	MEDIA_ANALYSIS_QUERY_KEY,
	runMediaAnalysisNow,
	saveMediaAnalysisEnabled,
	type MediaAnalysisStatus,
} from "@/lib/api/mediaAnalysis";

// How often the backlog numbers and the live state refresh while the card is on screen.
const REFRESH_MS = 10_000;

const SECONDARY_BUTTON =
	"px-4 py-2 bg-secondary text-secondary-foreground rounded-lg hover:bg-secondary/80 transition flex items-center gap-2 cursor-pointer disabled:cursor-not-allowed";

function lastRunLine(status: MediaAnalysisStatus): string {
	const run = status.lastRun;
	if (!run) return "No pass has run yet";
	const when = new Date(run.timestamp).toLocaleString();
	const took = formatDuration(Math.max(1, Math.round(run.durationMs / 1000)));
	return run.status === "success"
		? `${when}, took ${took}`
		: `${when}, failed after ${took}`;
}

// The switch for automatic analysis, what the server runs now, and how much is left.
export default function MediaAnalysisSettings({
	canSave,
}: {
	canSave: boolean;
}) {
	const queryClient = useQueryClient();
	const queryKey = [MEDIA_ANALYSIS_QUERY_KEY, "status"];
	const [error, setError] = useState<string | null>(null);
	const [started, setStarted] = useState(false);

	// The status needs the settings permission. Other users see nothing here.
	const {
		data: status,
		isPending,
		isError,
	} = useQuery({
		queryKey,
		queryFn: getMediaAnalysisStatus,
		refetchInterval: REFRESH_MS,
		retry: false,
	});

	const toggle = useMutation({
		mutationFn: saveMediaAnalysisEnabled,
		onSuccess: () => {
			setError(null);
			queryClient.invalidateQueries({ queryKey });
		},
		onError: (err: unknown) =>
			setError(apiErrorMessage(err, "Failed to save the switch")),
	});
	const runNow = useMutation({
		mutationFn: runMediaAnalysisNow,
		onSuccess: () => {
			setError(null);
			setStarted(true);
			setTimeout(() => setStarted(false), 5000);
			queryClient.invalidateQueries({ queryKey });
		},
		onError: (err: unknown) =>
			setError(apiErrorMessage(err, "The pass could not start")),
	});

	if (isError) return null;

	const enabled =
		toggle.isPending && toggle.variables !== undefined
			? toggle.variables
			: (status?.enabled ?? true);

	return (
		<div className="mb-4 p-4 bg-accent/50 rounded-lg border border-border">
			<h3 className="font-semibold mb-1 flex items-center gap-2">
				<ScanSearch className="w-4 h-4" />
				Media analysis
			</h3>
			<p className="text-sm text-muted-foreground mb-3">
				Finds intros, recaps and credits, makes seek bar thumbnails and
				measures the loudness, tempo and mood of music. New files are
				analyzed soon after they arrive, and the server runs as many at
				once as it has room for. Viewers always come first.
			</p>
			{isPending || !status ? (
				<Loader2 className="w-5 h-5 animate-spin text-primary" />
			) : (
				<div className="space-y-3">
					<button
						type="button"
						role="switch"
						aria-checked={enabled}
						disabled={!canSave || toggle.isPending}
						onClick={() => toggle.mutate(!enabled)}
						className="w-full text-left flex items-center justify-between gap-6 py-4 cursor-pointer disabled:cursor-not-allowed"
					>
						<div className="min-w-0">
							<div className="text-sm font-medium">
								Analyze automatically
							</div>
							<p className="text-xs text-muted-foreground mt-0.5">
								On by default. Run now and the button on each
								item work either way.
							</p>
						</div>
						<span
							className={`relative inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-colors ${
								enabled ? "bg-primary" : "bg-muted"
							}`}
						>
							<span
								className={`inline-block h-4 w-4 transform rounded-full bg-white transition-transform ${
									enabled ? "translate-x-6" : "translate-x-1"
								}`}
							/>
						</span>
					</button>
					{status.enabled ? (
						<BackgroundWorkStatus state={status.background} />
					) : (
						<p className="text-sm">
							Automatic analysis is off. Run now still analyzes
							everything waiting.
						</p>
					)}
					<div className="flex flex-wrap items-center gap-2">
						<button
							onClick={() => runNow.mutate()}
							disabled={runNow.isPending}
							className={SECONDARY_BUTTON}
						>
							{runNow.isPending ? (
								<Loader2 className="w-4 h-4 animate-spin" />
							) : (
								<Play className="w-4 h-4" />
							)}
							Run now
						</button>
						{started && (
							<span className="text-sm text-green-800 dark:text-green-200">
								Started
							</span>
						)}
					</div>
					<dl className="grid grid-cols-2 gap-2 text-sm max-w-md">
						<dt className="text-muted-foreground">
							Files waiting for analysis
						</dt>
						<dd>{status.analysisWaiting}</dd>
						<dt className="text-muted-foreground">
							Files waiting for thumbnails
						</dt>
						<dd>{status.thumbnailsWaiting}</dd>
						<dt className="text-muted-foreground">
							Files analyzed
						</dt>
						<dd>
							{status.analyzedFiles}
							{status.failedFiles > 0 &&
								`, ${status.failedFiles} failed`}
						</dd>
						<dt className="text-muted-foreground">Last pass</dt>
						<dd>{lastRunLine(status)}</dd>
						<dt className="text-muted-foreground">
							Last file analyzed
						</dt>
						<dd>
							{status.lastAnalyzedAt
								? new Date(
										status.lastAnalyzedAt,
									).toLocaleString()
								: "None yet"}
						</dd>
					</dl>
				</div>
			)}
			{error && <p className="text-sm text-destructive mt-2">{error}</p>}
		</div>
	);
}
