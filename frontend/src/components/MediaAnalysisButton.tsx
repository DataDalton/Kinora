"use client";

import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Loader2, ScanSearch, X } from "lucide-react";
import { usePermissions } from "@/contexts/PermissionContext";
import { useModalDismiss } from "@/hooks/useModalDismiss";
import { apiErrorMessage } from "@/lib/apiError";
import {
	analyzeItemNow,
	getItemAnalysis,
	MEDIA_ANALYSIS_QUERY_KEY,
	type AnalyzedFile,
	type AnalyzedMediaType,
} from "@/lib/api/mediaAnalysis";
import { formatTimecode } from "@/lib/playback/time";

// How often the results refresh while the dialog is open.
const REFRESH_MS = 5000;

const MARKER_NAMES: Record<string, string> = {
	intro: "Intro",
	recap: "Recap",
	credits: "Credits",
	preview: "Preview",
};

const SOURCE_NAMES: Record<string, string> = {
	chapters: "chapter names",
	fingerprint: "matching audio",
	blackframes: "black frames and silence",
	manual: "set by hand",
	mesh: "from the mesh",
};

function fileName(path: string): string {
	return path.split(/[\\/]/).pop() || path;
}

function analysisLine(file: AnalyzedFile): string {
	const { analysis } = file;
	if (analysis.error) return `Analysis failed. ${analysis.error}`;
	if (!analysis.analyzedAt) return "Waiting for analysis";
	const when = new Date(analysis.analyzedAt).toLocaleString();
	return analysis.stale
		? `Analyzed ${when}, analyzing again`
		: `Analyzed ${when}`;
}

function thumbnailLine(file: AnalyzedFile): string {
	if (file.thumbnails)
		return `Seek bar thumbnails ready, one every ${file.thumbnails.interval} s`;
	if (file.analysis.thumbnailsError)
		return `Thumbnails failed. ${file.analysis.thumbnailsError}`;
	if (file.analysis.thumbnailsRequestedAt) return "Making thumbnails";
	return "No thumbnails yet";
}

function FileResults({ file }: { file: AnalyzedFile }) {
	return (
		<li className="p-3 rounded-lg border border-border space-y-2">
			<p className="text-sm font-medium break-all">
				{fileName(file.path)}
			</p>
			<p className="text-xs text-muted-foreground">
				{analysisLine(file)}
			</p>
			{file.markers.length > 0 ? (
				<ul className="space-y-1">
					{file.markers.map((marker) => (
						<li
							key={`${marker.kind}-${marker.start}`}
							className="flex flex-wrap items-center gap-2 text-sm"
						>
							<span className="px-2 py-0.5 rounded-md bg-primary/20 text-primary text-xs font-semibold">
								{MARKER_NAMES[marker.kind] ?? marker.kind}
							</span>
							<span className="font-mono">
								{formatTimecode(marker.start)} to{" "}
								{formatTimecode(marker.end)}
							</span>
							<span className="text-xs text-muted-foreground">
								{[
									marker.source
										? (SOURCE_NAMES[marker.source] ??
											marker.source)
										: null,
									marker.confidence !== null
										? `${Math.round(marker.confidence * 100)}% sure`
										: null,
								]
									.filter(Boolean)
									.join(", ")}
							</span>
						</li>
					))}
				</ul>
			) : (
				file.analysis.analyzedAt && (
					<p className="text-sm text-muted-foreground">
						No intro, recap or credits found
					</p>
				)
			)}
			<p className="text-xs text-muted-foreground">
				{thumbnailLine(file)}
			</p>
		</li>
	);
}

export function AnalysisDialog({
	mediaType,
	mediaId,
	title,
	queuedFiles,
	onClose,
}: {
	mediaType: AnalyzedMediaType;
	mediaId: number;
	title?: string;
	queuedFiles: number | null;
	onClose: () => void;
}) {
	const backdrop = useModalDismiss({ onClose, closeOnOutsideClick: true });
	const { data, isPending, isError, error } = useQuery({
		queryKey: [MEDIA_ANALYSIS_QUERY_KEY, "item", mediaType, mediaId],
		queryFn: () => getItemAnalysis(mediaType, mediaId),
		refetchInterval: REFRESH_MS,
	});

	return (
		<div
			className="fixed inset-0 bg-black/50 flex items-center justify-center z-50 p-4"
			{...backdrop}
		>
			<div
				role="dialog"
				aria-label="Video analysis"
				className="bg-card text-card-foreground rounded-lg max-w-2xl w-full max-h-[90vh] overflow-y-auto border border-border"
			>
				<div className="p-4 border-b border-border flex items-start justify-between gap-3">
					<div className="min-w-0">
						<h2 className="text-lg font-semibold">
							Video analysis
						</h2>
						{title && (
							<p className="text-sm text-muted-foreground truncate">
								{title}
							</p>
						)}
					</div>
					<button
						type="button"
						onClick={onClose}
						className="p-2 rounded-lg hover:bg-muted transition cursor-pointer"
						aria-label="Close"
					>
						<X className="w-4 h-4" />
					</button>
				</div>
				<div className="p-4 space-y-3">
					{queuedFiles !== null && (
						<p className="text-sm text-muted-foreground">
							{queuedFiles === 1
								? "1 file is queued."
								: `${queuedFiles} files are queued.`}{" "}
							Analysis waits while the server converts videos for
							viewers. Results show here as they finish.
						</p>
					)}
					{isPending ? (
						<Loader2 className="w-5 h-5 animate-spin text-primary" />
					) : isError ? (
						<p className="text-sm text-destructive">
							{apiErrorMessage(
								error,
								"Failed to load the results",
							)}
						</p>
					) : (
						<ul className="space-y-2">
							{data.files.map((file) => (
								<FileResults key={file.fileId} file={file} />
							))}
						</ul>
					)}
				</div>
			</div>
		</div>
	);
}

/**
 * Starts the intro, credits and thumbnail analysis of a movie, show or anime now and shows
 * the markers found. Only admins see it.
 */
export default function MediaAnalysisButton({
	mediaType,
	mediaId,
	title,
	className,
}: {
	mediaType: AnalyzedMediaType;
	mediaId: number;
	title?: string;
	className: string;
}) {
	const { hasPermission } = usePermissions();
	const [open, setOpen] = useState(false);
	const [startError, setStartError] = useState<string | null>(null);
	const start = useMutation({
		mutationFn: () => analyzeItemNow(mediaType, mediaId),
		onSuccess: () => {
			setStartError(null);
			setOpen(true);
		},
		onError: (error: unknown) =>
			setStartError(
				apiErrorMessage(error, "Failed to start the analysis"),
			),
	});

	if (!hasPermission("system.settings")) return null;

	return (
		<>
			<button
				type="button"
				onClick={() => start.mutate()}
				disabled={start.isPending}
				className={className}
				title="Find the intro, recap and credits and make seek bar thumbnails now"
			>
				{start.isPending ? (
					<Loader2 className="w-5 h-5 animate-spin" />
				) : (
					<ScanSearch className="w-5 h-5" />
				)}
				Analyze now
			</button>
			{startError && (
				<span role="alert" className="text-sm text-destructive">
					{startError}
				</span>
			)}
			{open && (
				<AnalysisDialog
					mediaType={mediaType}
					mediaId={mediaId}
					title={title}
					queuedFiles={start.data?.files ?? null}
					onClose={() => setOpen(false)}
				/>
			)}
		</>
	);
}
