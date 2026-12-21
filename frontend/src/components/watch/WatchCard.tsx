"use client";

import {
	memo,
	useEffect,
	useRef,
	type CSSProperties,
	type ReactNode,
} from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Film, Music2, Play, Sparkles, Tv } from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { playHref } from "@/components/player/PlayButtons";
import type { PlaybackMediaType } from "@/lib/api/playback";
import { setVideoQueue } from "@/lib/playback/videoQueue";
import { prefetchPlayback } from "@/lib/playback/prefetch";
import { SPOILER_IMAGE_STYLE, useSpoilerFree } from "./spoilers";
import { FrameLayer } from "./MomentImage";
import {
	useMusicPlayer,
	type MusicTrack,
} from "@/components/player/MusicPlayerContext";
import {
	cardDetailHref,
	isPlayableMediaType,
	progressPercent,
	watchImageUrl,
	type CardMediaType,
	type WatchCard as Card,
} from "@/lib/api/watch";

export type CardVariant = "poster" | "wide";

export const POSTER_CARD_WIDTH = "clamp(124px, 13vw, 220px)";
export const WIDE_CARD_WIDTH = "clamp(232px, 24vw, 400px)";

const PLACEHOLDER_ICONS: Partial<Record<CardMediaType, LucideIcon>> = {
	movie: Film,
	show: Tv,
	episode: Tv,
	anime: Sparkles,
	anime_episode: Sparkles,
	album: Music2,
	track: Music2,
};

// Wide cards suit episodes and anything resumed, posters suit titles and albums.
export function cardVariantFor(card: Card, rowKind?: string): CardVariant {
	if (rowKind === "continue") return "wide";
	if (card.mediaType === "episode" || card.mediaType === "anime_episode")
		return "wide";
	return "poster";
}

function trackFromCard(card: Card): MusicTrack {
	return {
		id: card.id,
		title: card.title,
		artist: card.subtitle,
		artworkUrl: watchImageUrl(card.posterPath, "w342"),
	};
}

// Plays a card. Videos open the player route, tracks play in the music player.
export function usePlayCard() {
	const router = useRouter();
	const musicPlayer = useMusicPlayer();
	// With queue set, the videos after the chosen one play in order once it ends, as for a
	// shuffle. Without it any earlier queue is dropped, so next episode rules apply.
	return (
		cards: Card[],
		startIndex = 0,
		options: { queue?: boolean } = {},
	) => {
		const card = cards[startIndex];
		if (!card) return;
		if (card.mediaType === "track") {
			const tracks = cards.filter((entry) => entry.mediaType === "track");
			musicPlayer.playQueue(
				tracks.map(trackFromCard),
				Math.max(tracks.indexOf(card), 0),
			);
			return;
		}
		if (isPlayableMediaType(card.mediaType)) {
			const videos = (options.queue ? cards : [card])
				.slice(options.queue ? startIndex : 0)
				.filter(
					(entry) =>
						entry.playable &&
						entry.mediaType !== "track" &&
						isPlayableMediaType(entry.mediaType),
				);
			setVideoQueue(
				videos.map((entry) => ({
					mediaType: entry.mediaType as PlaybackMediaType,
					mediaId: entry.id,
					title: entry.title,
				})),
			);
			const href = playHref(card.mediaType, card.id);
			router.push(videos.length > 1 ? `${href}?queue=1` : href);
			return;
		}
		const detail = cardDetailHref(card);
		if (detail) router.push(detail);
	};
}

// Where a card leads. Continue and next up cards play directly, titles open details.
export function cardTarget(card: Card, variant: CardVariant): string | null {
	if (
		variant === "wide" &&
		card.playable &&
		isPlayableMediaType(card.mediaType) &&
		card.mediaType !== "track"
	)
		return playHref(card.mediaType, card.id);
	return cardDetailHref(card);
}

export function ProgressLine({ percent }: { percent: number | null }) {
	if (percent === null) return null;
	return (
		<div
			className="absolute bottom-0 left-0 right-0 h-1.5 bg-black/60"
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

interface WatchCardProps {
	card: Card;
	variant: CardVariant;
	// The other cards of the row, so a track card queues its neighbours. Other cards ignore
	// it.
	siblings?: Card[];
}

// Time a playable card holds the focus or the pointer before its start is prefetched, so
// moving across a row prefetches nothing.
const PREFETCH_DELAY_MS = 300;

// Prefetches the start of a card that plays at once, after it held the focus for a moment.
function usePrefetchOnFocus(card: Card, enabled: boolean) {
	const timer = useRef<number | null>(null);
	useEffect(
		() => () => {
			if (timer.current !== null) window.clearTimeout(timer.current);
		},
		[],
	);
	if (!enabled) return {};
	const start = () => {
		if (timer.current !== null) return;
		timer.current = window.setTimeout(() => {
			timer.current = null;
			if (
				card.mediaType === "movie" ||
				card.mediaType === "episode" ||
				card.mediaType === "anime_episode"
			)
				void prefetchPlayback(card.mediaType, card.id);
		}, PREFETCH_DELAY_MS);
	};
	const stop = () => {
		if (timer.current !== null) window.clearTimeout(timer.current);
		timer.current = null;
	};
	return {
		onFocus: start,
		onPointerEnter: start,
		onBlur: stop,
		onPointerLeave: stop,
	};
}

// The button of a card that plays instead of opening a page. Only these cards read the music
// player, so a playing track leaves the others alone.
function PlayCardButton({
	card,
	siblings,
	label,
	className,
	style,
	children,
}: {
	card: Card;
	siblings?: Card[];
	label: string;
	className: string;
	style: CSSProperties;
	children: ReactNode;
}) {
	const playCard = usePlayCard();
	const cards = siblings ?? [card];
	return (
		<button
			type="button"
			onClick={() => playCard(cards, Math.max(cards.indexOf(card), 0))}
			className={className}
			style={style}
			aria-label={`Play ${label}`}
			data-card-id={`${card.mediaType}:${card.id}`}
		>
			{children}
		</button>
	);
}

function WatchCard({ card, variant, siblings }: WatchCardProps) {
	const spoilerFree = useSpoilerFree();
	const wide = variant === "wide";
	const image = wide
		? watchImageUrl(
				card.stillPath ?? card.backdropPath ?? card.posterPath,
				"w780",
			)
		: watchImageUrl(card.posterPath, "w342");
	const percent = progressPercent(card.progress);
	const Placeholder = PLACEHOLDER_ICONS[card.mediaType] ?? Film;
	const target = cardTarget(card, variant);
	const square = card.mediaType === "album" || card.mediaType === "track";
	const watched = card.progress?.watched === true;
	const isEpisode =
		card.mediaType === "episode" || card.mediaType === "anime_episode";
	// Without a TMDB still, a wide episode card shows a frame of the episode's file over the
	// series backdrop.
	const frame = wide && isEpisode && !card.stillPath ? card.frameUrl : null;
	// Stills and frames of unwatched episodes stay blurred for a profile that hides spoilers.
	const hideEpisodePicture = spoilerFree && wide && !watched && isEpisode;
	const hideStill = hideEpisodePicture && !!card.stillPath;
	const showTitle = card.show?.title;
	const label = [
		showTitle && showTitle !== card.title ? showTitle : null,
		card.title,
		card.subtitle,
		card.year ? String(card.year) : null,
		watched ? "watched" : null,
	]
		.filter(Boolean)
		.join(", ");

	const artwork = (
		<div
			className="relative w-full overflow-hidden rounded-xl bg-muted"
			style={{
				aspectRatio: wide ? "16 / 9" : square ? "1 / 1" : "2 / 3",
			}}
		>
			{image ? (
				// eslint-disable-next-line @next/next/no-img-element -- remote artwork at a size picked per card
				<img
					src={image}
					alt=""
					loading="lazy"
					decoding="async"
					className="absolute inset-0 w-full h-full object-cover"
					style={hideStill ? SPOILER_IMAGE_STYLE : undefined}
					data-spoiler-hidden={hideStill ? "" : undefined}
				/>
			) : (
				<div className="absolute inset-0 flex items-center justify-center text-muted-foreground">
					<Placeholder className="w-10 h-10" />
				</div>
			)}
			{frame && (
				<FrameLayer
					key={frame}
					src={frame}
					spoiler={hideEpisodePicture}
				/>
			)}
			{card.badge && (
				<span className="absolute top-2 left-2 px-2 py-0.5 rounded-md text-xs font-semibold bg-black/70 text-white">
					{card.badge}
				</span>
			)}
			{wide && card.playable && (
				<span className="absolute inset-0 flex items-center justify-center">
					<span className="p-3 rounded-full bg-black/60 text-white">
						<Play className="w-6 h-6" />
					</span>
				</span>
			)}
			<ProgressLine percent={percent} />
		</div>
	);

	const caption = (
		<div className="mt-2 min-w-0 text-left">
			<p className="font-medium truncate text-foreground">
				{wide && showTitle ? showTitle : card.title}
			</p>
			<p className="text-sm text-muted-foreground truncate">
				{wide && showTitle
					? (card.subtitle ?? card.title)
					: (card.subtitle ?? (card.year ? String(card.year) : " "))}
			</p>
		</div>
	);

	const style = { width: wide ? WIDE_CARD_WIDTH : POSTER_CARD_WIDTH };
	// Cards that play at once get their start ready while they hold the focus.
	const prefetch = usePrefetchOnFocus(
		card,
		wide &&
			card.playable &&
			card.mediaType !== "track" &&
			isPlayableMediaType(card.mediaType),
	);
	const className =
		"watch-card block flex-shrink-0 rounded-xl p-1 cursor-pointer";

	if (card.mediaType === "track" || (!target && card.playable)) {
		return (
			<PlayCardButton
				card={card}
				siblings={siblings}
				label={label}
				className={className}
				style={style}
			>
				{artwork}
				{caption}
			</PlayCardButton>
		);
	}
	if (!target) {
		return (
			<div
				className={className}
				style={style}
				tabIndex={0}
				aria-label={label}
				data-card-id={`${card.mediaType}:${card.id}`}
			>
				{artwork}
				{caption}
			</div>
		);
	}
	// Cards are never prefetched. A screen of rows holds dozens of them, and the page a card
	// opens loads its data from the API when it mounts.
	return (
		<Link
			href={target}
			prefetch={false}
			className={className}
			style={style}
			aria-label={label}
			data-card-id={`${card.mediaType}:${card.id}`}
			{...prefetch}
		>
			{artwork}
			{caption}
		</Link>
	);
}

// A grid that grows renders only its new cards.
export default memo(WatchCard);
