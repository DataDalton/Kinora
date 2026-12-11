"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { CloudDownload, Film, Loader2, Play } from "lucide-react";
import {
	aboutTime,
	ARRIVING_QUERY_KEY,
	ARRIVING_REFRESH_MS,
	arrivingLabel,
	arrivingStatus,
	arrivingText,
	getArriving,
	preparePartial,
	type ArrivingEntry,
	type PartialMediaType,
} from "@/lib/api/libraryTieIns";
import { apiErrorMessage } from "@/lib/apiError";
import { watchImageUrl } from "@/lib/api/watch";
import { POSTER_CARD_WIDTH } from "./WatchCard";
import ScrollRow from "./ScrollRow";

// How often a play request that waits for enough of the file asks again.
const PREPARE_RETRY_MS = 5_000;
// Episodes of one download offered to play while it downloads, at most.
const MAX_PLAY_TARGETS = 6;

const secondaryButton =
	"watch-focus inline-flex items-center gap-2 px-5 py-3 rounded-lg bg-white/10 text-white font-semibold hover:bg-white/20 transition cursor-pointer disabled:opacity-50 backdrop-blur-sm";

export function useArriving(
	mediaType?: "movie" | "show" | "anime",
	mediaId?: number,
) {
	return useQuery({
		queryKey: [ARRIVING_QUERY_KEY, mediaType ?? "all", mediaId ?? 0],
		queryFn: () => getArriving(mediaType, mediaId),
		refetchInterval: ARRIVING_REFRESH_MS,
		staleTime: 5_000,
	});
}

function ArrivingProgress({ entry }: { entry: ArrivingEntry }) {
	const percent = Math.round(entry.progress * 100);
	return (
		<div
			className="absolute bottom-0 left-0 right-0 h-1.5 bg-black/60"
			role="progressbar"
			aria-label="Downloaded"
			aria-valuemin={0}
			aria-valuemax={100}
			aria-valuenow={percent}
		>
			<div
				className="h-full bg-primary"
				style={{ width: `${percent}%` }}
			/>
		</div>
	);
}

// The Watch home row of downloads of monitored items still on their way.
export function ArrivingSoonRow() {
	const { data } = useArriving();
	const entries = data?.entries ?? [];
	if (entries.length === 0) return null;
	return (
		<section aria-labelledby="watch-row-arriving" className="relative">
			<div
				className="flex flex-wrap items-center gap-3 mb-1"
				style={{ paddingInline: "var(--watch-gutter)" }}
			>
				<h2
					id="watch-row-arriving"
					className="font-semibold"
					style={{ fontSize: "clamp(1.15rem, 1.6vw, 1.6rem)" }}
				>
					Arriving soon
				</h2>
			</div>
			<ScrollRow
				label="Arriving soon"
				itemCount={entries.length}
				className="flex gap-3 overflow-x-auto py-3"
				style={{ paddingInline: "var(--watch-gutter)" }}
				rowId="arriving"
			>
				{entries.map((entry) => {
					const image = watchImageUrl(entry.posterPath, "w342");
					return (
						<Link
							key={entry.hash}
							href={`/watch/${entry.mediaType}/${entry.mediaId}`}
							prefetch={false}
							className="watch-card block flex-shrink-0 rounded-xl p-1 cursor-pointer"
							style={{ width: POSTER_CARD_WIDTH }}
							aria-label={`${entry.title}, ${arrivingText(entry)}`}
							data-card-id={`arriving:${entry.hash}`}
						>
							<div
								className="relative w-full overflow-hidden rounded-xl bg-muted"
								style={{ aspectRatio: "2 / 3" }}
							>
								{image ? (
									// eslint-disable-next-line @next/next/no-img-element -- remote artwork at a size picked per card
									<img
										src={image}
										alt=""
										loading="lazy"
										decoding="async"
										className="absolute inset-0 w-full h-full object-cover"
									/>
								) : (
									<div className="absolute inset-0 flex items-center justify-center text-muted-foreground">
										<Film className="w-10 h-10" />
									</div>
								)}
								<span className="absolute top-2 left-2 px-2 py-0.5 rounded-md text-xs font-semibold bg-black/70 text-white">
									{entry.state === "importing" ||
									entry.state === "finishing"
										? "Adding"
										: `${Math.round(entry.progress * 100)}%`}
								</span>
								<ArrivingProgress entry={entry} />
							</div>
							<div className="mt-2 min-w-0 text-left">
								<p className="font-medium truncate text-foreground">
									{entry.title}
								</p>
								<p className="text-sm text-muted-foreground truncate">
									{entry.mediaType === "movie"
										? arrivingStatus(entry)
										: `${arrivingLabel(entry)}, ${arrivingStatus(entry).toLowerCase()}`}
								</p>
							</div>
						</Link>
					);
				})}
			</ScrollRow>
		</section>
	);
}

interface PlayTarget {
	mediaType: PartialMediaType;
	id: number;
	label: string;
}

function playTargets(entry: ArrivingEntry): PlayTarget[] {
	if (entry.mediaType === "movie")
		return [
			{
				mediaType: "movie",
				id: entry.mediaId,
				label: "Play while downloading",
			},
		];
	return entry.episodes
		.filter((episode) => !episode.hasFile)
		.slice(0, MAX_PLAY_TARGETS)
		.map((episode) => ({
			mediaType: episode.mediaType,
			id: episode.id,
			label:
				entry.episodes.length === 1 || episode.episode === null
					? "Play while downloading"
					: `Play episode ${episode.episode} while downloading`,
		}));
}

// Plays one item of a downloading release once enough of it is there, asking again until then.
function PlayWhileDownloadingButton({ target }: { target: PlayTarget }) {
	const router = useRouter();
	const [waiting, setWaiting] = useState(false);
	const [notice, setNotice] = useState<string | null>(null);
	const [error, setError] = useState<string | null>(null);

	useEffect(() => {
		if (!waiting) return;
		let stopped = false;
		let timer: number | null = null;
		const attempt = async () => {
			try {
				const readiness = await preparePartial(
					target.mediaType,
					target.id,
				);
				if (stopped) return;
				if (readiness.ready) {
					router.push(
						`/play/${target.mediaType}/${target.id}?downloading=1`,
					);
					return;
				}
				setNotice(
					readiness.secondsUntilReady !== null
						? `Starts once enough has arrived, in ${aboutTime(readiness.secondsUntilReady)}`
						: "Starts once enough has arrived",
				);
				timer = window.setTimeout(
					() => void attempt(),
					PREPARE_RETRY_MS,
				);
			} catch (failure) {
				if (stopped) return;
				setWaiting(false);
				setNotice(null);
				setError(
					apiErrorMessage(
						failure,
						"Playing while downloading could not start.",
					),
				);
			}
		};
		void attempt();
		return () => {
			stopped = true;
			if (timer !== null) window.clearTimeout(timer);
		};
	}, [waiting, target.mediaType, target.id, router]);

	return (
		<span className="inline-flex flex-col gap-1">
			<button
				type="button"
				onClick={() => {
					setError(null);
					setWaiting((current) => !current);
					setNotice(null);
				}}
				className={secondaryButton}
				aria-pressed={waiting}
			>
				{waiting ? (
					<Loader2 className="w-5 h-5 animate-spin" />
				) : (
					<Play className="w-5 h-5" />
				)}
				{waiting ? "Cancel" : target.label}
			</button>
			{notice && <span className="text-sm text-white/85">{notice}</span>}
			{error && (
				<span className="text-sm text-destructive" role="alert">
					{error}
				</span>
			)}
		</span>
	);
}

// What of an item is still downloading, on its Watch detail page.
export function ArrivingBanner({
	mediaType,
	mediaId,
}: {
	mediaType: string;
	mediaId: number;
}) {
	const supported =
		mediaType === "movie" || mediaType === "show" || mediaType === "anime";
	const { data } = useQuery({
		queryKey: [ARRIVING_QUERY_KEY, mediaType, mediaId],
		queryFn: () =>
			getArriving(mediaType as "movie" | "show" | "anime", mediaId),
		refetchInterval: ARRIVING_REFRESH_MS,
		staleTime: 5_000,
		enabled: supported,
	});
	const entries = data?.entries ?? [];
	if (!supported || entries.length === 0) return null;
	return (
		<div className="flex flex-col gap-4 mt-5" aria-label="Arriving soon">
			{entries.map((entry) => {
				const percent = Math.round(entry.progress * 100);
				const canPlay =
					data?.playWhileDownloading &&
					(entry.state === "downloading" ||
						entry.state === "stalled");
				return (
					<div
						key={entry.hash}
						className="flex flex-col gap-2"
						style={{ maxWidth: 520 }}
					>
						<p className="inline-flex items-center gap-2 text-white/85">
							<CloudDownload className="w-5 h-5" />
							<span>{arrivingText(entry)}</span>
						</p>
						<div
							className="w-full h-1.5 bg-white/20 rounded-full overflow-hidden"
							role="progressbar"
							aria-label={`${arrivingLabel(entry)} downloaded`}
							aria-valuemin={0}
							aria-valuemax={100}
							aria-valuenow={percent}
						>
							<div
								className="h-full bg-primary"
								style={{ width: `${percent}%` }}
							/>
						</div>
						{canPlay && (
							<div className="flex flex-wrap gap-3">
								{playTargets(entry).map((target) => (
									<PlayWhileDownloadingButton
										key={`${target.mediaType}:${target.id}`}
										target={target}
									/>
								))}
							</div>
						)}
					</div>
				);
			})}
		</div>
	);
}
