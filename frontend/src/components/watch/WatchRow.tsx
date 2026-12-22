"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useInfiniteQuery } from "@tanstack/react-query";
import { ChevronRight, Dices, Loader2, Shuffle } from "lucide-react";
import {
	pickerContextHref,
	shufflePicks,
	type PickContext,
} from "@/lib/api/discovery";
import {
	getShuffle,
	getWatchRowPage,
	WATCH_QUERY_KEY,
	type RandomScope,
	type WatchCard as Card,
	type WatchRow as Row,
} from "@/lib/api/watch";
import WatchCard, { cardVariantFor, usePlayCard } from "./WatchCard";
import ContinueCard from "./ContinueCard";
import ScrollRow from "./ScrollRow";
import { withCleanup } from "@/lib/withCleanup";

export const ROW_PAGE_SIZE = 20;

// The shuffle scope and value of a genre or collection row, from ids such as
// "genre:Action" and "collection:4".
export function rowShuffleScope(
	row: Pick<Row, "id" | "kind">,
): { scope: RandomScope; value: string } | null {
	const separator = row.id.indexOf(":");
	if (separator < 0) return null;
	const prefix = row.id.slice(0, separator);
	const value = row.id.slice(separator + 1);
	if (prefix === "genre" || prefix === "collection")
		return { scope: prefix, value };
	return null;
}

// Section of the browse page each card type belongs to.
const BROWSE_SECTION_OF: Record<string, "movies" | "shows" | "music"> = {
	movie: "movies",
	show: "shows",
	anime: "shows",
	episode: "shows",
	anime_episode: "shows",
	album: "music",
	track: "music",
};

// Browse page of each Recently Added row, sorted by when titles were added.
const RECENT_ROW_PAGES: Record<string, string> = {
	"recent-movies": "/watch/movies?sort=added",
	"recent-shows": "/watch/shows?sort=added",
	"recent-anime": "/watch/shows?sort=added",
	"recent-albums": "/watch/music?sort=added",
};

// The browse page holding most of a genre row's cards. Ties go to movies, then shows.
function genreSection(cards: Card[]): "movies" | "shows" | "music" {
	const counts = { movies: 0, shows: 0, music: 0 };
	for (const card of cards) {
		const section = BROWSE_SECTION_OF[card.mediaType];
		if (section) counts[section] += 1;
	}
	if (counts.movies >= counts.shows && counts.movies >= counts.music)
		return "movies";
	return counts.shows >= counts.music ? "shows" : "music";
}

// The page that lists everything a row draws from, or null for rows that have none.
export function rowPageHref(
	row: Pick<Row, "id" | "kind" | "items">,
): string | null {
	const separator = row.id.indexOf(":");
	const prefix = separator < 0 ? row.id : row.id.slice(0, separator);
	const value = separator < 0 ? "" : row.id.slice(separator + 1);
	if (prefix === "collection" && value)
		return `/watch/collections/${encodeURIComponent(value)}`;
	if (prefix === "genre" && value)
		return `/watch/${genreSection(row.items)}?genre=${encodeURIComponent(value)}`;
	if (row.kind === "pick")
		return `/watch/picker?row=${encodeURIComponent(row.id)}`;
	if (row.kind === "later" || row.kind === "catchup") return "/watch/later";
	if (RECENT_ROW_PAGES[row.id]) return RECENT_ROW_PAGES[row.id];
	// because:<mediaType>:<id> rows open the seed title, whose page lists more like it.
	if (prefix === "because") {
		const [mediaType, id] = value.split(":");
		if (mediaType && /^\d+$/.test(id ?? ""))
			return `/watch/${mediaType}/${id}`;
	}
	return null;
}

// Plays a shuffled list. Tracks queue in the music player, videos queue for the player.
export function useShufflePlay() {
	const playCard = usePlayCard();
	const [busy, setBusy] = useState(false);
	const [error, setError] = useState<string | null>(null);
	const play = async (load: () => Promise<Card[]>) => {
		setBusy(true);
		setError(null);
		await withCleanup(
			async () => {
				try {
					const cards = await load();
					const playable = cards.filter((card) => card.playable);
					if (playable.length === 0)
						setError("Nothing here can play yet.");
					else playCard(playable, 0, { queue: true });
				} catch {
					setError("Shuffle did not start. Try again.");
				}
			},
			() => {
				setBusy(false);
			},
		);
	};
	const run = (scope: RandomScope, value?: string, mediaType?: string) =>
		play(() => getShuffle(scope, value, mediaType));
	return { run, play, busy, error };
}

// Loads the shuffled cards of a row, or null for rows that cannot shuffle. Genre and
// collection rows shuffle their scope, quick pick rows shuffle the picker's filter.
export function rowShuffleLoader(
	row: Pick<Row, "id" | "kind">,
): (() => Promise<Card[]>) | null {
	const scope = rowShuffleScope(row);
	if (scope) return () => getShuffle(scope.scope, scope.value);
	if (row.kind === "pick") return () => shufflePicks({ row: row.id });
	return null;
}

// A round icon button with a label shown on hover and keyboard focus.
function RowIconLink({ href, label }: { href: string; label: string }) {
	return (
		<Link
			href={href}
			aria-label={label}
			data-tip="See all"
			className="watch-focus watch-icon-button"
		>
			<ChevronRight aria-hidden />
		</Link>
	);
}

function RowShuffleButton({
	load,
	label,
}: {
	load: () => Promise<Card[]>;
	label: string;
}) {
	const shuffle = useShufflePlay();
	return (
		<>
			<button
				type="button"
				onClick={() => shuffle.play(load)}
				disabled={shuffle.busy}
				aria-label={label}
				data-tip="Shuffle"
				className="watch-focus watch-icon-button"
			>
				{shuffle.busy ? (
					<Loader2 className="animate-spin" aria-hidden />
				) : (
					<Shuffle aria-hidden />
				)}
			</button>
			{shuffle.error && (
				<span className="text-sm text-destructive" role="alert">
					{shuffle.error}
				</span>
			)}
		</>
	);
}

// Card types the picker can pick from.
const PICKABLE_TYPES = new Set([
	"movie",
	"show",
	"anime",
	"episode",
	"anime_episode",
]);

export function hasPickableCards(cards: Card[]): boolean {
	return cards.some((card) => PICKABLE_TYPES.has(card.mediaType));
}

// Opens the picker narrowed to a genre or a collection. mediaType limits the types, such as "show,anime".
export function PickSomethingLink({
	scope,
	value,
	mediaType,
	label,
}: {
	scope: PickContext["scope"];
	value: string;
	mediaType?: string;
	label: string;
}) {
	return (
		<Link
			href={pickerContextHref(scope, value, mediaType)}
			aria-label={label}
			className="watch-focus inline-flex items-center gap-2 px-3 py-1.5 rounded-lg bg-muted text-sm font-medium hover:bg-accent transition cursor-pointer"
		>
			<Dices className="w-4 h-4" />
			Pick something
		</Link>
	);
}

// mediaType limits the shuffle to one or more title types separated by commas, such as "show,anime".
export function ShuffleButton({
	scope,
	value,
	label,
	mediaType,
}: {
	scope: RandomScope;
	value?: string;
	label: string;
	mediaType?: string;
}) {
	const shuffle = useShufflePlay();
	return (
		<span className="inline-flex items-center gap-2">
			<button
				type="button"
				onClick={() => shuffle.run(scope, value, mediaType)}
				disabled={shuffle.busy}
				className="watch-focus inline-flex items-center gap-2 px-3 py-1.5 rounded-lg bg-muted text-sm font-medium hover:bg-accent transition cursor-pointer disabled:opacity-50"
				aria-label={label}
			>
				{shuffle.busy ? (
					<Loader2 className="w-4 h-4 animate-spin" />
				) : (
					<Shuffle className="w-4 h-4" />
				)}
				Shuffle
			</button>
			{shuffle.error && (
				<span className="text-sm text-destructive" role="alert">
					{shuffle.error}
				</span>
			)}
		</span>
	);
}

export default function WatchRow({ row }: { row: Row }) {
	const scrollerRef = useRef<HTMLDivElement>(null);
	const sentinelRef = useRef<HTMLDivElement>(null);

	// The home screen holds the first cards of the row and stays the only source for them, so
	// a refreshed home shows at once. This query holds the pages after those, which start
	// over when the first cards are others.
	const query = useInfiniteQuery({
		queryKey: [
			WATCH_QUERY_KEY,
			"row",
			row.id,
			row.items.map((card) => `${card.mediaType}:${card.id}`),
		],
		queryFn: ({ pageParam }) =>
			getWatchRowPage(row.id, pageParam, ROW_PAGE_SIZE),
		initialPageParam: row.items.length,
		getNextPageParam: (lastPage, pages) =>
			lastPage.more
				? pages.reduce(
						(total, page) => total + page.items.length,
						row.items.length,
					)
				: undefined,
		// Loads nothing until the row is scrolled to its end. Pages loaded by then reload only
		// when they are marked out of date.
		enabled: (current) => current.state.data !== undefined,
		staleTime: Infinity,
	});

	const cards: Card[] = [];
	const seen = new Set<string>();
	for (const items of [
		row.items,
		...(query.data?.pages ?? []).map((page) => page.items),
	]) {
		for (const card of items) {
			const key = `${card.mediaType}:${card.id}`;
			if (seen.has(key)) continue;
			seen.add(key);
			cards.push(card);
		}
	}

	const { isFetchingNextPage, fetchNextPage } = query;
	const hasNextPage = query.data ? query.hasNextPage : row.more;

	// Loads the next page when the end of the row comes into view.
	useEffect(() => {
		const sentinel = sentinelRef.current;
		if (
			!sentinel ||
			!hasNextPage ||
			typeof IntersectionObserver === "undefined"
		)
			return;
		const observer = new IntersectionObserver(
			(entries) => {
				if (
					entries.some((entry) => entry.isIntersecting) &&
					!isFetchingNextPage
				)
					void fetchNextPage();
			},
			{ root: scrollerRef.current, rootMargin: "0px 600px 0px 0px" },
		);
		observer.observe(sentinel);
		return () => observer.disconnect();
	}, [hasNextPage, isFetchingNextPage, fetchNextPage]);

	const shuffleLoader = rowShuffleLoader(row);
	const pageHref = rowPageHref(row);
	const headingId = `watch-row-${row.id.replace(/[^a-zA-Z0-9_-]/g, "-")}`;

	return (
		<section aria-labelledby={headingId} className="relative">
			<div
				className="flex flex-wrap items-center gap-2 mb-1"
				style={{ paddingInline: "var(--watch-gutter)" }}
			>
				<h2
					id={headingId}
					className="font-semibold"
					style={{ fontSize: "clamp(1.15rem, 1.6vw, 1.6rem)" }}
				>
					{row.title}
				</h2>
				{pageHref && (
					<RowIconLink
						href={pageHref}
						label={`See all ${row.title}`}
					/>
				)}
				{shuffleLoader && (
					<RowShuffleButton
						load={shuffleLoader}
						label={`Shuffle ${row.title}`}
					/>
				)}
			</div>
			<ScrollRow
				label={row.title}
				itemCount={cards.length}
				scrollerRef={scrollerRef}
				className="flex gap-3 overflow-x-auto py-3"
				style={{ paddingInline: "var(--watch-gutter)" }}
				rowId={row.id}
			>
				{cards.map((card) => {
					const key = `${card.mediaType}:${card.id}`;
					const siblings =
						card.mediaType === "track" ? cards : undefined;
					return row.kind === "continue" ? (
						<ContinueCard
							key={key}
							card={card}
							siblings={siblings}
						/>
					) : (
						<WatchCard
							key={key}
							card={card}
							variant={cardVariantFor(card, row.kind)}
							siblings={siblings}
						/>
					);
				})}
				{hasNextPage && (
					<div
						ref={sentinelRef}
						className="flex-shrink-0 flex items-center justify-center w-16"
						data-spatial-skip
					>
						{isFetchingNextPage && (
							<Loader2 className="w-6 h-6 animate-spin text-muted-foreground" />
						)}
					</div>
				)}
			</ScrollRow>
		</section>
	);
}
