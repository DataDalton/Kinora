"use client";

import {
	useEffect,
	useMemo,
	useState,
	useSyncExternalStore,
	type ReactNode,
} from "react";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import {
	Clock,
	Film,
	History,
	Info,
	Play,
	Quote,
	Search,
	SearchX,
	X,
} from "lucide-react";
import { playHref } from "@/components/player/PlayButtons";
import {
	DISCOVERY_QUERY_KEY,
	quotePlayTarget,
	searchQuotes,
	type QuoteResult,
} from "@/lib/api/discovery";
import { cardDetailHref, watchImageUrl } from "@/lib/api/watch";
import type { VideoMediaType } from "@/lib/api/playerExtras";
import { MomentImage, useFrameLinks } from "./MomentImage";
import { useActiveProfile } from "./useViewerProfiles";
import {
	WATCH_PAGE_PADDING,
	WatchEmptyState,
	WatchPageMessage,
	watchSmallButton,
	watchSmallPrimaryButton,
} from "./WatchPageParts";

const SEARCH_DELAY_MS = 350;
const MIN_QUERY_LENGTH = 2;
// Recent searches kept per profile in this browser.
const RECENT_LIMIT = 8;
const RECENT_KEY_PREFIX = "kinora.quoteSearches.";
// Placeholder cards drawn while a search runs.
const SKELETON_CARDS = 6;
const SHRINK_TRANSITION =
	"min-height 320ms ease, padding 320ms ease, font-size 320ms ease";

// Sent on the window when this tab changes a recent list, as storage events reach only other tabs.
const RECENT_EVENT = "kinora-quote-searches";

function recentKey(profileId: number | undefined): string {
	return `${RECENT_KEY_PREFIX}${profileId ?? "default"}`;
}

function parseRecent(raw: string | null): string[] {
	try {
		const stored = JSON.parse(raw ?? "[]");
		return Array.isArray(stored)
			? stored.filter((entry) => typeof entry === "string")
			: [];
	} catch {
		return [];
	}
}

function readRaw(profileId: number | undefined): string | null {
	try {
		return window.localStorage.getItem(recentKey(profileId));
	} catch {
		return null;
	}
}

export function readRecentSearches(profileId: number | undefined): string[] {
	return parseRecent(readRaw(profileId));
}

function subscribeRecent(onChange: () => void): () => void {
	window.addEventListener("storage", onChange);
	window.addEventListener(RECENT_EVENT, onChange);
	return () => {
		window.removeEventListener("storage", onChange);
		window.removeEventListener(RECENT_EVENT, onChange);
	};
}

// The profile's recent searches, empty while the page renders on the server.
function useRecentSearches(profileId: number | undefined): string[] {
	const raw = useSyncExternalStore(
		subscribeRecent,
		() => readRaw(profileId),
		() => null,
	);
	return useMemo(() => parseRecent(raw), [raw]);
}

// Puts a search first in the profile's recent list, without repeats, and returns the list.
export function rememberSearch(
	profileId: number | undefined,
	query: string,
): string[] {
	const recent = [
		query,
		...readRecentSearches(profileId).filter(
			(entry) => entry.toLowerCase() !== query.toLowerCase(),
		),
	].slice(0, RECENT_LIMIT);
	try {
		window.localStorage.setItem(
			recentKey(profileId),
			JSON.stringify(recent),
		);
		window.dispatchEvent(new Event(RECENT_EVENT));
	} catch {
		// Without local storage no recent list is kept.
	}
	return recent;
}

function forgetSearches(profileId: number | undefined): void {
	try {
		window.localStorage.removeItem(recentKey(profileId));
		window.dispatchEvent(new Event(RECENT_EVENT));
	} catch {
		// Nothing was stored.
	}
}

// The words of a search that a line is highlighted by.
export function searchWords(query: string): string[] {
	return query
		.toLowerCase()
		.split(/[^\p{L}\p{N}']+/u)
		.filter((word) => word.length >= MIN_QUERY_LENGTH);
}

// A line with the words of the search marked.
export function HighlightedLine({
	text,
	words,
}: {
	text: string;
	words: string[];
}) {
	if (words.length === 0) return <>{text}</>;
	const escaped = words.map((word) =>
		word.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"),
	);
	const pattern = new RegExp(`(${escaped.join("|")})`, "giu");
	const parts: ReactNode[] = text.split(pattern).map((part, index) =>
		index % 2 === 1 ? (
			<mark
				key={index}
				className="bg-primary/20 text-foreground rounded px-1"
			>
				{part}
			</mark>
		) : (
			part
		),
	);
	return <>{parts}</>;
}

function QuoteCard({
	result,
	words,
	frame,
}: {
	result: QuoteResult;
	words: string[];
	frame: string | null | undefined;
}) {
	const card = result.card;
	const image = watchImageUrl(
		card.stillPath ?? card.backdropPath ?? card.posterPath,
		"w780",
	);
	const target = quotePlayTarget(result);
	const detail = cardDetailHref(card);
	const name = card.show?.title ?? card.title;
	const episode = card.show ? card.subtitle : card.year;
	const play = card.playable
		? playHref(target.mediaType, target.id, target.startSeconds)
		: null;

	const artwork = (
		<>
			<MomentImage still={image} frame={frame} icon={Film} />
			<div
				className="absolute inset-0"
				style={{
					background:
						"linear-gradient(to top, rgba(10, 10, 10, 0.8) 0%, rgba(10, 10, 10, 0) 50%)",
				}}
			/>
			{play && (
				<span className="absolute inset-0 flex items-center justify-center">
					<span className="p-3 rounded-full bg-black/60 text-white">
						<Play className="w-6 h-6" />
					</span>
				</span>
			)}
			<span className="absolute left-2 bottom-2 inline-flex items-center gap-1.5 px-2 py-1 rounded-md bg-black/70 text-white text-sm font-mono font-semibold">
				<Clock className="w-3.5 h-3.5" />
				{result.time}
			</span>
		</>
	);

	return (
		<li className="flex flex-col rounded-2xl overflow-hidden border border-border bg-card">
			{play ? (
				<Link
					href={play}
					prefetch={false}
					className="watch-focus relative block bg-muted"
					style={{ aspectRatio: "16 / 9" }}
					tabIndex={-1}
					aria-hidden
				>
					{artwork}
				</Link>
			) : (
				<div
					className="relative bg-muted"
					style={{ aspectRatio: "16 / 9" }}
				>
					{artwork}
				</div>
			)}
			<div className="flex-1 flex flex-col gap-3 p-4">
				<div className="min-w-0">
					<p className="font-semibold truncate">{name}</p>
					<p className="text-sm text-muted-foreground truncate">
						{[episode, result.time].filter(Boolean).join(" · ")}
					</p>
				</div>
				<div className="space-y-1">
					{result.before && (
						<p className="text-sm text-muted-foreground">
							{result.before}
						</p>
					)}
					<p
						className="text-lg pl-3 border-l-2 border-primary/50"
						data-quote-line
					>
						&ldquo;
						<HighlightedLine text={result.text} words={words} />
						&rdquo;
					</p>
					{result.after && (
						<p className="text-sm text-muted-foreground">
							{result.after}
						</p>
					)}
				</div>
				<div
					className="flex flex-wrap items-center gap-2"
					style={{ marginTop: "auto" }}
				>
					{play && (
						<Link
							href={play}
							prefetch={false}
							className={watchSmallPrimaryButton}
							aria-label={`Play ${name} at ${result.time}`}
						>
							<Play className="w-4 h-4" />
							Play from here
						</Link>
					)}
					{detail && (
						<Link
							href={detail}
							prefetch={false}
							className={watchSmallButton}
							aria-label={`Open ${name}`}
						>
							<Info className="w-4 h-4" />
							Open
						</Link>
					)}
				</div>
			</div>
		</li>
	);
}

function SkeletonCards() {
	return (
		<ul
			className="grid gap-5"
			style={RESULT_GRID_STYLE}
			aria-label="Searching"
			aria-busy
		>
			{Array.from({ length: SKELETON_CARDS }, (_, index) => (
				<li
					key={index}
					className="rounded-2xl overflow-hidden border border-border bg-card animate-pulse"
				>
					<div
						className="bg-muted"
						style={{ aspectRatio: "16 / 9" }}
					/>
					<div className="p-4 space-y-3">
						<div
							className="h-4 rounded bg-muted"
							style={{ width: "60%" }}
						/>
						<div
							className="h-3 rounded bg-muted"
							style={{ width: "35%" }}
						/>
						<div
							className="h-5 rounded bg-muted"
							style={{ width: "90%" }}
						/>
					</div>
				</li>
			))}
		</ul>
	);
}

const RESULT_GRID_STYLE = {
	gridTemplateColumns: "repeat(auto-fill, minmax(min(100%, 400px), 1fr))",
};

export default function QuoteSearch({
	initialQuery = "",
	onQueryChange,
}: {
	initialQuery?: string;
	onQueryChange?: (query: string) => void;
}) {
	const [text, setText] = useState(initialQuery);
	const [query, setQuery] = useState(initialQuery.trim());
	const { data: profile, isPending: profilePending } = useActiveProfile();
	const profileId = profile?.id;
	const recent = useRecentSearches(profileId);

	useEffect(() => {
		const timer = setTimeout(() => {
			const trimmed = text.trim();
			setQuery(trimmed);
			onQueryChange?.(trimmed);
		}, SEARCH_DELAY_MS);
		return () => clearTimeout(timer);
		// onQueryChange is a navigation callback and does not change the query.
		// eslint-disable-next-line react-hooks/exhaustive-deps
	}, [text]);

	const enabled = query.length >= MIN_QUERY_LENGTH;
	const { data, isError } = useQuery({
		queryKey: [DISCOVERY_QUERY_KEY, "quotes", query],
		// A search that found lines joins the recent list.
		queryFn: async () => {
			const found = await searchQuotes(query);
			if (found.results.length > 0) rememberSearch(profileId, query);
			return found;
		},
		// Waits for the profile, so the search is remembered on the right one.
		enabled: enabled && !profilePending,
		staleTime: 60_000,
	});

	// The hero stays until the box holds a search, then shrinks into a bar at the top.
	const active = text.trim().length >= MIN_QUERY_LENGTH || enabled;
	const words = searchWords(query);
	const frameLinks = useFrameLinks(
		(data?.results ?? []).map((result) => {
			const target = quotePlayTarget(result);
			return {
				mediaType: target.mediaType as VideoMediaType,
				mediaId: target.id,
				at: result.startSeconds,
			};
		}),
	);

	return (
		<div style={{ padding: WATCH_PAGE_PADDING }}>
			<section
				aria-label="Find a line"
				className="flex flex-col items-center justify-center text-center"
				style={{
					minHeight: active ? 0 : "calc(100vh - 220px)",
					paddingBottom: active ? 32 : 48,
					transition: SHRINK_TRANSITION,
				}}
			>
				<div
					className={`flex items-center justify-center gap-4 ${
						active ? "flex-row mb-5" : "flex-col mb-8"
					}`}
				>
					<span
						className="inline-flex items-center justify-center flex-shrink-0 rounded-full bg-primary/10 text-primary"
						style={{
							width: active ? 44 : 88,
							height: active ? 44 : 88,
							transition: "width 320ms ease, height 320ms ease",
						}}
						aria-hidden
					>
						<Quote className={active ? "w-5 h-5" : "w-10 h-10"} />
					</span>
					<div className="space-y-2">
						<h1
							className="font-bold"
							style={{
								fontSize: active
									? "clamp(1.5rem, 2vw, 2rem)"
									: "clamp(2.25rem, 4vw, 3.5rem)",
								transition: SHRINK_TRANSITION,
							}}
						>
							Find a line
						</h1>
						{!active && (
							<p
								className="text-lg text-muted-foreground"
								style={{ maxWidth: 680 }}
							>
								Search the subtitles of the library and jump to
								the moment a line is spoken.
							</p>
						)}
					</div>
				</div>
				<label
					className="relative block w-full"
					style={{ maxWidth: 880 }}
				>
					<span className="sr-only">A line of dialogue</span>
					<Search className="w-7 h-7 text-muted-foreground absolute left-5 top-1/2 -translate-y-1/2 pointer-events-none" />
					<input
						type="search"
						value={text}
						onChange={(event) => setText(event.target.value)}
						placeholder="Type a line you remember"
						autoFocus
						data-spatial-default
						className="watch-focus w-full rounded-2xl bg-muted border-2 border-border focus:border-primary/50 focus:outline-none placeholder:text-muted-foreground shadow-xl"
						style={{
							fontSize: "clamp(1.25rem, 2vw, 1.75rem)",
							padding: active
								? "14px 20px 14px 64px"
								: "20px 24px 20px 64px",
							transition: "padding 320ms ease",
						}}
					/>
				</label>
				{!active && recent.length > 0 && (
					<div
						className="flex flex-wrap items-center justify-center gap-2 mt-6"
						style={{ maxWidth: 880 }}
					>
						<span className="inline-flex items-center gap-1.5 text-sm text-muted-foreground">
							<History className="w-4 h-4" />
							Recent
						</span>
						{recent.map((entry) => (
							<button
								key={entry}
								type="button"
								onClick={() => setText(entry)}
								className="watch-focus px-3 py-1 rounded-full bg-muted text-sm font-medium hover:bg-accent transition cursor-pointer"
							>
								{entry}
							</button>
						))}
						<button
							type="button"
							onClick={() => forgetSearches(profileId)}
							className="watch-focus inline-flex items-center gap-1 px-2 py-1 rounded-full text-sm text-muted-foreground hover:text-foreground transition cursor-pointer"
							aria-label="Clear recent searches"
						>
							<X className="w-3.5 h-3.5" />
							Clear
						</button>
					</div>
				)}
			</section>
			{active && (
				<div>
					{!enabled || (!data && !isError) ? (
						<SkeletonCards />
					) : isError ? (
						<WatchPageMessage>
							<p className="text-lg text-destructive">
								Search failed. Try again.
							</p>
						</WatchPageMessage>
					) : data && data.results.length === 0 ? (
						<div className="mx-auto" style={{ maxWidth: 880 }}>
							<WatchEmptyState
								compact
								icon={SearchX}
								title="No matching line"
								text={
									<>
										No line in the library matches &ldquo;
										{query}&rdquo;. Try fewer words, or the
										part of the line you are surest of.
									</>
								}
							/>
						</div>
					) : data ? (
						<>
							{!data.exact && (
								<p className="mb-4 text-sm text-muted-foreground text-center">
									No line has these words in this order. These
									lines hold every word.
								</p>
							)}
							<ul
								className="grid gap-5"
								style={RESULT_GRID_STYLE}
								aria-label="Matching lines"
							>
								{data.results.map((result, index) => (
									<QuoteCard
										key={`${result.card.mediaType}:${result.card.id}:${result.startSeconds}`}
										result={result}
										words={words}
										frame={frameLinks[index]}
									/>
								))}
							</ul>
						</>
					) : null}
				</div>
			)}
		</div>
	);
}
