"use client";

import { useState } from "react";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { Dices, Info, Loader2, Play } from "lucide-react";
import { playHref } from "@/components/player/PlayButtons";
import { canResume } from "@/lib/playback/resume";
import { formatTimecode } from "@/lib/playback/time";
import {
	cardDetailHref,
	getRandomCard,
	getWatchSummary,
	isDetailMediaType,
	isPlayableMediaType,
	progressPercent,
	WATCH_QUERY_KEY,
	watchImageUrl,
	type DetailMediaType,
	type WatchCard,
	type WatchRow,
} from "@/lib/api/watch";
import { usePlayCard } from "./WatchCard";
import { withCleanup } from "@/lib/withCleanup";

// The card the hero features, the first continue watching item, else the first recent one.
export function pickHeroCard(rows: WatchRow[]): {
	card: WatchCard;
	resume: boolean;
} | null {
	const continueRow = rows.find((row) => row.kind === "continue");
	if (continueRow?.items[0])
		return { card: continueRow.items[0], resume: true };
	const recent = rows.find((row) => row.id.startsWith("recent-"));
	const card = recent?.items[0] ?? rows[0]?.items[0];
	return card ? { card, resume: false } : null;
}

// The item whose detail describes a card, the series for an episode.
function detailOf(
	card: WatchCard,
): { type: DetailMediaType; id: number } | null {
	if (isDetailMediaType(card.mediaType))
		return { type: card.mediaType, id: card.id };
	if (card.show) return { type: card.show.type, id: card.show.id };
	return null;
}

export function PlaySomethingButton() {
	const playCard = usePlayCard();
	const [busy, setBusy] = useState(false);
	const [error, setError] = useState<string | null>(null);
	const run = async () => {
		setBusy(true);
		setError(null);
		await withCleanup(
			async () => {
				try {
					const card = await getRandomCard("library");
					if (card) playCard([card]);
					else setError("Nothing new to play right now.");
				} catch {
					setError("Nothing could be picked. Try again.");
				}
			},
			() => {
				setBusy(false);
			},
		);
	};
	return (
		<>
			<button
				type="button"
				onClick={run}
				disabled={busy}
				className="watch-focus inline-flex items-center gap-2 px-5 py-3 rounded-lg bg-white/10 text-white font-semibold hover:bg-white/20 transition cursor-pointer disabled:opacity-50 backdrop-blur-sm"
			>
				{busy ? (
					<Loader2 className="w-5 h-5 animate-spin" />
				) : (
					<Dices className="w-5 h-5" />
				)}
				Play something
			</button>
			{error && (
				<span
					className="text-sm text-destructive self-center"
					role="alert"
				>
					{error}
				</span>
			)}
		</>
	);
}

export default function WatchHero({ rows }: { rows: WatchRow[] }) {
	const featured = pickHeroCard(rows);
	const detailRef = featured ? detailOf(featured.card) : null;
	const { data: detail } = useQuery({
		queryKey: [
			WATCH_QUERY_KEY,
			"item-summary",
			detailRef?.type,
			detailRef?.id,
		],
		queryFn: () => getWatchSummary(detailRef!.type, detailRef!.id),
		enabled: detailRef !== null,
		staleTime: 60_000,
	});

	if (!featured) {
		return (
			<div
				className="flex flex-wrap gap-3"
				style={{ padding: "96px var(--watch-gutter) 24px" }}
			>
				<PlaySomethingButton />
			</div>
		);
	}

	const { card, resume } = featured;
	const backdrop = watchImageUrl(
		detail?.backdropPath ??
			card.backdropPath ??
			card.stillPath ??
			card.posterPath,
		"w1280",
	);
	const logo = watchImageUrl(detail?.logoPath, "w500");
	const title = card.show?.title ?? detail?.title ?? card.title;
	const percent = progressPercent(card.progress);
	const playable = card.playable && isPlayableMediaType(card.mediaType);
	const detailHref = cardDetailHref(card);
	const overview = detail?.overview;

	return (
		<section
			className="relative w-full overflow-hidden"
			style={{ minHeight: "min(78vh, 760px)" }}
			aria-label="Featured"
		>
			{backdrop && (
				// eslint-disable-next-line @next/next/no-img-element -- remote backdrop sized for the hero
				<img
					src={backdrop}
					alt=""
					className="absolute inset-0 w-full h-full object-cover"
				/>
			)}
			<div className="watch-hero-shade absolute inset-0" />
			<div
				className="relative flex flex-col justify-end h-full"
				style={{
					minHeight: "min(78vh, 760px)",
					padding: "96px var(--watch-gutter) 40px",
					maxWidth: 900,
				}}
			>
				{resume && (
					<p className="text-sm font-semibold uppercase tracking-wider text-primary mb-2">
						Continue watching
					</p>
				)}
				{logo ? (
					// eslint-disable-next-line @next/next/no-img-element -- title logo from TMDB
					<img
						src={logo}
						alt={title}
						className="mb-4 object-contain object-left"
						style={{ maxHeight: 140, maxWidth: "min(80vw, 520px)" }}
					/>
				) : (
					<h1
						className="font-bold text-white mb-3"
						style={{
							fontSize: "clamp(2rem, 5vw, 4rem)",
							lineHeight: 1.05,
						}}
					>
						{title}
					</h1>
				)}
				{card.show && card.subtitle && (
					<p className="text-lg text-white/80 mb-2">
						{card.subtitle}
					</p>
				)}
				{overview && (
					<p
						className="watch-clamp-3 text-white/80 mb-6"
						style={{
							fontSize: "clamp(1rem, 1.3vw, 1.25rem)",
							maxWidth: 720,
						}}
					>
						{overview}
					</p>
				)}
				{percent !== null && (
					<div
						className="w-full h-1.5 bg-white/20 rounded-full overflow-hidden mb-5"
						style={{ maxWidth: 360 }}
					>
						<div
							className="h-full bg-primary"
							style={{ width: `${percent}%` }}
						/>
					</div>
				)}
				<div className="flex flex-wrap gap-3">
					{playable && (
						<Link
							href={playHref(
								card.mediaType as Parameters<
									typeof playHref
								>[0],
								card.id,
							)}
							data-spatial-default
							className="watch-focus inline-flex items-center gap-2 px-6 py-3 rounded-lg bg-primary text-primary-foreground font-semibold hover:opacity-90 transition"
						>
							<Play className="w-5 h-5" />
							{resume && canResume(card.progress)
								? `Resume from ${formatTimecode(card.progress.position)}`
								: "Play"}
						</Link>
					)}
					{detailHref && (
						<Link
							href={detailHref}
							className="watch-focus inline-flex items-center gap-2 px-5 py-3 rounded-lg bg-white/10 text-white font-semibold hover:bg-white/20 transition backdrop-blur-sm"
						>
							<Info className="w-5 h-5" />
							More info
						</Link>
					)}
					<PlaySomethingButton />
				</div>
			</div>
		</section>
	);
}
