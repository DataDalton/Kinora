"use client";

import { useEffect, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import {
	Check,
	Clock,
	Film,
	LayoutGrid,
	Loader2,
	Music,
	Plus,
	Search,
	Sparkles,
	Tv,
	X,
	type LucideIcon,
} from "lucide-react";
import { usePermissions } from "@/contexts/PermissionContext";
import { createRequest } from "@/lib/api/requests";
import { apiErrorMessage } from "@/lib/apiError";
import {
	searchWatch,
	WATCH_QUERY_KEY,
	watchImageUrl,
	type RequestableResult,
	type RequestState,
	type WatchSearchType,
} from "@/lib/api/watch";
import WatchCard, { POSTER_CARD_WIDTH, cardVariantFor } from "./WatchCard";
import LaterToggle from "./LaterToggle";

const SEARCH_DELAY_MS = 300;
const MIN_QUERY_LENGTH = 2;

// The type chips. All searches every type.
const TYPE_CHIPS: {
	value: WatchSearchType | null;
	label: string;
	icon: LucideIcon;
}[] = [
	{ value: null, label: "All", icon: LayoutGrid },
	{ value: "movie", label: "Movies", icon: Film },
	{ value: "show", label: "Shows", icon: Tv },
	{ value: "anime", label: "Anime", icon: Sparkles },
	{ value: "music", label: "Music", icon: Music },
];

// The search type an address names, or null for every type.
export function searchTypeOf(value: string | null): WatchSearchType | null {
	return (
		TYPE_CHIPS.find((chip) => chip.value !== null && chip.value === value)
			?.value ?? null
	);
}

// The search page address of a query and type.
export function searchHref(
	query: string,
	type: WatchSearchType | null,
): string {
	const params = new URLSearchParams();
	if (query) params.set("q", query);
	if (type) params.set("type", type);
	const text = params.toString();
	return text ? `/watch/search?${text}` : "/watch/search";
}

const REQUEST_STATE_LABELS: Record<RequestState, string> = {
	pending: "Requested",
	approved: "Approved, downloading soon",
	denied: "Request declined",
	cancelled: "Request cancelled",
};

export function RequestCard({ result }: { result: RequestableResult }) {
	const { canRequest } = usePermissions();
	const [state, setState] = useState<RequestState | null>(
		result.requestStatus,
	);
	const request = useMutation({
		meta: { inlineError: true },
		mutationFn: () =>
			createRequest({
				mediaType: result.mediaType,
				externalId: result.externalId,
				title: result.title,
				posterPath: result.posterPath ?? undefined,
				year: result.year ?? undefined,
				overview: result.overview ?? undefined,
			}),
		onSuccess: (created) => setState(created.status ?? "pending"),
	});
	const poster = watchImageUrl(result.posterPath, "w342");
	const allowed = canRequest(result.mediaType);
	const open = state === null || state === "cancelled" || state === "denied";
	const square = result.mediaType === "album";

	return (
		<li className="flex-shrink-0" style={{ width: POSTER_CARD_WIDTH }}>
			<div
				className="relative w-full overflow-hidden rounded-xl bg-muted"
				style={{ aspectRatio: square ? "1 / 1" : "2 / 3" }}
			>
				{poster ? (
					// eslint-disable-next-line @next/next/no-img-element -- remote poster from the metadata provider
					<img
						src={poster}
						alt=""
						loading="lazy"
						className="absolute inset-0 w-full h-full object-cover"
					/>
				) : (
					<div className="absolute inset-0 flex items-center justify-center text-muted-foreground">
						<Film className="w-10 h-10" />
					</div>
				)}
			</div>
			<p className="mt-2 font-medium truncate">{result.title}</p>
			<p className="text-sm text-muted-foreground truncate">
				{result.year ?? " "}
			</p>
			{state && !(open && allowed) && (
				<p className="mt-2 inline-flex items-center gap-1.5 text-sm text-primary">
					{state === "pending" ? (
						<Clock className="w-4 h-4" />
					) : state === "approved" ? (
						<Check className="w-4 h-4" />
					) : (
						<X className="w-4 h-4" />
					)}
					{REQUEST_STATE_LABELS[state]}
				</p>
			)}
			{open && allowed && (
				<button
					type="button"
					onClick={() => request.mutate()}
					disabled={request.isPending}
					className="watch-focus mt-2 w-full inline-flex items-center justify-center gap-2 px-3 py-2 rounded-lg bg-primary text-primary-foreground font-medium hover:opacity-90 transition cursor-pointer disabled:opacity-50"
					aria-label={`Request ${result.title}`}
				>
					{request.isPending ? (
						<Loader2 className="w-4 h-4 animate-spin" />
					) : (
						<Plus className="w-4 h-4" />
					)}
					Request
				</button>
			)}
			<LaterToggle
				compact
				item={{
					mediaType: result.mediaType,
					externalId: result.externalId,
					title: result.title,
					year: result.year,
					posterPath: result.posterPath,
				}}
			/>
			{request.isError && (
				<p className="mt-1 text-sm text-destructive" role="alert">
					{apiErrorMessage(
						request.error,
						"The request was not sent.",
					)}
				</p>
			)}
		</li>
	);
}

// onQueryChange is told the settled query and the chosen type, for keeping both in the address.
export default function WatchSearch({
	initialQuery = "",
	initialType = null,
	onQueryChange,
}: {
	initialQuery?: string;
	initialType?: WatchSearchType | null;
	onQueryChange?: (query: string, type: WatchSearchType | null) => void;
}) {
	const [text, setText] = useState(initialQuery);
	const [query, setQuery] = useState(initialQuery.trim());
	const [type, setType] = useState<WatchSearchType | null>(initialType);

	const chooseType = (next: WatchSearchType | null) => {
		setType(next);
		onQueryChange?.(query, next);
	};

	useEffect(() => {
		const timer = setTimeout(() => {
			const trimmed = text.trim();
			setQuery(trimmed);
			onQueryChange?.(trimmed, type);
		}, SEARCH_DELAY_MS);
		return () => clearTimeout(timer);
		// onQueryChange is a navigation callback and does not change the query.
		// eslint-disable-next-line react-hooks/exhaustive-deps
	}, [text]);

	const enabled = query.length >= MIN_QUERY_LENGTH;
	const { data, isFetching, isError } = useQuery({
		queryKey: [WATCH_QUERY_KEY, "search", query, type],
		queryFn: () => searchWatch(query, type),
		enabled,
		staleTime: 30_000,
	});

	return (
		<div style={{ padding: "96px var(--watch-gutter) 48px" }}>
			<label className="relative block" style={{ maxWidth: 960 }}>
				<span className="sr-only">Search</span>
				<Search className="w-7 h-7 text-muted-foreground absolute left-5 top-1/2 -translate-y-1/2 pointer-events-none" />
				<input
					type="search"
					value={text}
					onChange={(event) => setText(event.target.value)}
					placeholder="Movies, shows, anime and music"
					autoFocus
					data-spatial-default
					className="watch-focus w-full rounded-2xl bg-muted border-2 border-border focus:border-primary/50 focus:outline-none placeholder:text-muted-foreground"
					style={{
						fontSize: "clamp(1.25rem, 2.2vw, 2rem)",
						padding: "18px 20px 18px 64px",
					}}
				/>
			</label>

			<div
				className="flex flex-wrap gap-2 mt-4"
				role="group"
				aria-label="Type"
			>
				{TYPE_CHIPS.map((chip) => {
					const active = chip.value === type;
					return (
						<button
							key={chip.label}
							type="button"
							aria-pressed={active}
							onClick={() => chooseType(chip.value)}
							className={`watch-focus inline-flex items-center gap-2 px-3 py-1.5 rounded-full text-sm font-medium transition cursor-pointer ${
								active
									? "bg-primary text-primary-foreground"
									: "bg-muted hover:bg-accent"
							}`}
						>
							<chip.icon className="w-4 h-4" />
							{chip.label}
						</button>
					);
				})}
			</div>

			<div className="mt-10 space-y-10">
				{!enabled ? (
					<p className="text-lg text-muted-foreground">
						Type at least two letters to search.
					</p>
				) : isError ? (
					<p className="text-lg text-destructive">
						Search failed. Try again.
					</p>
				) : !data && isFetching ? (
					<Loader2 className="w-10 h-10 animate-spin text-muted-foreground" />
				) : data ? (
					<>
						<section
							aria-label="In your library"
							className="space-y-4"
						>
							<h2 className="text-2xl font-semibold">
								In your library
							</h2>
							{data.library.length === 0 ? (
								<p className="text-muted-foreground">
									Nothing in the library matches &ldquo;
									{query}&rdquo;.
								</p>
							) : (
								<div className="flex flex-wrap gap-4">
									{data.library.map((card) => (
										<WatchCard
											key={`${card.mediaType}:${card.id}`}
											card={card}
											variant={cardVariantFor(card)}
											siblings={data.library}
										/>
									))}
								</div>
							)}
						</section>
						{data.requestable.length > 0 && (
							<section
								aria-label="Not in your library yet"
								className="space-y-4"
							>
								<h2 className="text-2xl font-semibold">
									Not in your library yet
								</h2>
								<ul className="flex flex-wrap gap-4">
									{data.requestable.map((result) => (
										<RequestCard
											key={`${result.mediaType}:${result.externalId}`}
											result={result}
										/>
									))}
								</ul>
							</section>
						)}
					</>
				) : null}
			</div>
		</div>
	);
}
