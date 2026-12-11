"use client";

import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle, Circle, Play, RotateCcw } from "lucide-react";
import { usePermissions } from "@/contexts/PermissionContext";
import {
	getNextEpisode,
	getSeriesProgress,
	getWatchProgress,
	NEXT_EPISODE_QUERY_KEY,
	progressKey,
	setWatched,
	WATCH_PROGRESS_QUERY_KEY,
	type PlaybackMediaType,
	type SessionMediaType,
	type ShowType,
	type WatchProgress,
} from "@/lib/api/playback";
import { formatTimecode } from "@/lib/playback/time";
import DeviceDownloadButton from "@/components/offline/DeviceDownloadButton";

export interface ProgressItem {
	mediaType: PlaybackMediaType;
	mediaId: number;
}

export function playHref(
	mediaType: SessionMediaType,
	mediaId: number,
	startSeconds?: number,
	fileId?: number,
): string {
	const base = `/play/${mediaType}/${mediaId}`;
	const query = new URLSearchParams();
	if (startSeconds !== undefined) query.set("t", String(startSeconds));
	if (fileId !== undefined) query.set("file", String(fileId));
	const search = query.toString();
	return search ? `${base}?${search}` : base;
}

// Watch progress for a list of items in one request, keyed by progressKey.
export function useWatchProgress(items: ProgressItem[], enabled = true) {
	const keys = items.map((item) => progressKey(item.mediaType, item.mediaId));
	return useQuery({
		queryKey: [WATCH_PROGRESS_QUERY_KEY, ...keys],
		queryFn: () => getWatchProgress(items),
		enabled: enabled && items.length > 0,
		staleTime: 30_000,
	});
}

// Watch progress of every episode of a show or anime in one request, keyed by progressKey.
export function useSeriesProgress(
	showType: ShowType,
	showId: number,
	enabled = true,
) {
	return useQuery({
		queryKey: [WATCH_PROGRESS_QUERY_KEY, "series", showType, showId],
		queryFn: () => getSeriesProgress(showType, showId),
		enabled,
		staleTime: 30_000,
	});
}

// Marks an item watched or unwatched and refreshes every progress and up next query.
export function useSetWatched() {
	const queryClient = useQueryClient();
	return useMutation({
		mutationFn: ({
			mediaType,
			mediaId,
			watched,
		}: ProgressItem & { watched: boolean }) =>
			setWatched(mediaType, mediaId, watched),
		onSuccess: () => {
			queryClient.invalidateQueries({
				queryKey: [WATCH_PROGRESS_QUERY_KEY],
			});
			queryClient.invalidateQueries({
				queryKey: [NEXT_EPISODE_QUERY_KEY],
			});
		},
	});
}

// A partly watched item has a saved position and is not finished.
export function isInProgress(progress: WatchProgress | undefined): boolean {
	return (
		!!progress &&
		!progress.watched &&
		progress.position > 0 &&
		progress.duration > 0
	);
}

export function WatchProgressBar({
	progress,
	className = "",
}: {
	progress: WatchProgress | undefined;
	className?: string;
}) {
	if (!isInProgress(progress)) return null;
	const percent = Math.min(
		(progress!.position / progress!.duration) * 100,
		100,
	);
	return (
		<div
			className={`h-1.5 w-full bg-muted rounded-full overflow-hidden ${className}`}
			role="progressbar"
			aria-label="Watched"
			aria-valuemin={0}
			aria-valuemax={100}
			aria-valuenow={Math.round(percent)}
		>
			<div
				className="h-full bg-primary"
				style={{ width: `${percent}%` }}
			/>
		</div>
	);
}

// Play or Resume for a movie, with the watched toggle beside it.
export function MoviePlayActions({
	movieId,
	hasFile,
	title = "This movie",
}: {
	movieId: number;
	hasFile: boolean;
	title?: string;
}) {
	const { hasPermission } = usePermissions();
	const canPlay = hasPermission("movies.play");
	const item: ProgressItem = { mediaType: "movie", mediaId: movieId };
	const { data } = useWatchProgress([item], canPlay);
	const markWatched = useSetWatched();
	if (!canPlay) return null;

	const progress = data?.[progressKey("movie", movieId)];
	const resumable = isInProgress(progress);
	const watched = progress?.watched === true;

	return (
		<div className="space-y-2">
			{hasFile && (
				<>
					<Link
						href={playHref("movie", movieId)}
						className="w-full flex items-center justify-center gap-2 px-4 py-3 bg-primary text-primary-foreground rounded-lg hover:opacity-90 transition font-medium cursor-pointer"
					>
						<Play className="w-5 h-5" />
						{resumable
							? `Resume from ${formatTimecode(progress!.position)}`
							: "Play"}
					</Link>
					<WatchProgressBar progress={progress} />
					{resumable && (
						<Link
							href={playHref("movie", movieId, 0)}
							className="w-full flex items-center justify-center gap-2 px-4 py-2.5 bg-card text-foreground border-2 border-border rounded-lg hover:bg-accent transition text-sm font-medium cursor-pointer"
						>
							<RotateCcw className="w-4 h-4" />
							Play from the start
						</Link>
					)}
					<DeviceDownloadButton
						target={{
							kind: "item",
							mediaType: "movie",
							mediaId: movieId,
						}}
						title={title}
					/>
				</>
			)}
			<button
				onClick={() =>
					markWatched.mutate({ ...item, watched: !watched })
				}
				disabled={markWatched.isPending}
				className="w-full flex items-center justify-center gap-2 px-4 py-2.5 bg-card text-foreground border-2 border-border rounded-lg hover:bg-accent transition text-sm font-medium cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
			>
				{watched ? (
					<Circle className="w-4 h-4" />
				) : (
					<CheckCircle className="w-4 h-4" />
				)}
				{watched ? "Mark as unwatched" : "Mark as watched"}
			</button>
		</div>
	);
}

// Plays the episode the user is up to, from GET /playback/next.
export function ShowPlayButton({
	showType,
	showId,
}: {
	showType: ShowType;
	showId: number;
}) {
	const { hasPermission } = usePermissions();
	const canPlay = hasPermission(
		showType === "anime" ? "anime.play" : "shows.play",
	);
	const { data: next } = useQuery({
		queryKey: [NEXT_EPISODE_QUERY_KEY, showType, showId],
		queryFn: () => getNextEpisode(showType, showId),
		enabled: canPlay,
		staleTime: 30_000,
	});
	if (!canPlay || !next) return null;

	const label =
		next.resumePosition > 0
			? `Continue ${next.title}`
			: `Play ${next.title}`;
	return (
		<Link
			href={playHref(next.mediaType, next.mediaId)}
			className="w-full flex items-center justify-center gap-2 px-4 py-3 bg-primary text-primary-foreground rounded-lg hover:opacity-90 transition font-medium cursor-pointer"
			title={
				next.resumePosition > 0
					? `Resume from ${formatTimecode(next.resumePosition)}`
					: undefined
			}
		>
			<Play className="w-5 h-5 flex-shrink-0" />
			<span className="truncate">{label}</span>
		</Link>
	);
}

// Play button and watched toggle for one episode row.
export function EpisodePlayControls({
	mediaType,
	mediaId,
	hasFile,
	progress,
	label,
}: ProgressItem & {
	hasFile: boolean;
	progress: WatchProgress | undefined;
	label: string;
}) {
	const markWatched = useSetWatched();
	const watched = progress?.watched === true;
	const resumable = isInProgress(progress);
	return (
		<>
			{hasFile && (
				<Link
					href={playHref(mediaType, mediaId)}
					className="p-1.5 rounded text-primary hover:bg-primary/20 transition cursor-pointer"
					title={
						resumable
							? `Resume from ${formatTimecode(progress!.position)}`
							: "Play"
					}
					aria-label={`${resumable ? "Resume" : "Play"} ${label}`}
				>
					<Play className="w-4 h-4" />
				</Link>
			)}
			{hasFile && (
				<DeviceDownloadButton
					variant="icon"
					target={{ kind: "item", mediaType, mediaId }}
					title={label}
				/>
			)}
			<button
				onClick={() =>
					markWatched.mutate({
						mediaType,
						mediaId,
						watched: !watched,
					})
				}
				disabled={markWatched.isPending}
				className={`p-1.5 rounded transition cursor-pointer disabled:cursor-not-allowed ${
					watched
						? "text-green-500 hover:bg-green-500/30"
						: "text-muted-foreground hover:bg-muted"
				}`}
				title={watched ? "Mark as unwatched" : "Mark as watched"}
				aria-label={`${watched ? "Mark as unwatched" : "Mark as watched"} ${label}`}
				aria-pressed={watched}
			>
				{watched ? (
					<CheckCircle className="w-4 h-4" />
				) : (
					<Circle className="w-4 h-4" />
				)}
			</button>
		</>
	);
}
