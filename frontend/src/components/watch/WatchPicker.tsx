"use client";

import { useState, type ReactNode } from "react";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { Dices, Loader2, Play, SearchX, Shuffle, X } from "lucide-react";
import SelectDropdown, { type SelectOption } from "@/components/SelectDropdown";
import {
	DISCOVERY_QUERY_KEY,
	getPickerOptions,
	getPicks,
	shufflePicks,
	type PickContext,
	type PickFilters,
	type PickMediaType,
	type VideoMediaType,
} from "@/lib/api/discovery";
import {
	getWatchCollections,
	WATCH_QUERY_KEY,
	type WatchCard as Card,
} from "@/lib/api/watch";
import WatchCard, { cardVariantFor, usePlayCard } from "./WatchCard";
import {
	WATCH_PAGE_PADDING,
	WatchEmptyState,
	WatchPageHeader,
} from "./WatchPageParts";
import { withCleanup } from "@/lib/withCleanup";

const PAGE_SIZE = 30;
const ANY = "";

const TYPE_LABELS: Record<PickMediaType, string> = {
	movie: "Movies",
	show: "Shows",
	anime: "Anime",
	"show,anime": "Shows and anime",
};

const PICK_MEDIA_TYPES: string[] = ["movie", "show", "anime", "show,anime"];

// The starting filters of a picker address, from its row, or its scope, value and mediaType.
export function filtersFromContext(
	context: PickContext | null,
	mediaType: string | null,
): PickFilters {
	const filters: PickFilters = {};
	if (context?.scope === "genre") filters.genre = context.value;
	if (context?.scope === "collection") {
		const id = Number(context.value);
		if (Number.isInteger(id) && id > 0) filters.collection = id;
	}
	if (mediaType && PICK_MEDIA_TYPES.includes(mediaType))
		filters.mediaType = mediaType as PickMediaType;
	return filters;
}

// The context a picker address names, or null when its scope is unknown or its value is empty.
export function pickContextOf(
	scope: string | null,
	value: string | null,
): PickContext | null {
	const text = value?.trim();
	if (!text) return null;
	if (scope === "genre") return { scope, value: text };
	if (scope === "collection" && /^\d+$/.test(text))
		return { scope, value: text };
	return null;
}
const LENGTH_OPTIONS: SelectOption<number>[] = [
	{ value: 0, label: "Any length" },
	{ value: 30, label: "Up to 30 minutes" },
	{ value: 45, label: "Up to 45 minutes" },
	{ value: 60, label: "Up to 1 hour" },
	{ value: 90, label: "Up to 1 hour 30 minutes" },
	{ value: 120, label: "Up to 2 hours" },
	{ value: 150, label: "Up to 2 hours 30 minutes" },
];
const RATING_OPTIONS: SelectOption<number>[] = [
	{ value: 0, label: "Any rating" },
	{ value: 6, label: "6 and up" },
	{ value: 7, label: "7 and up" },
	{ value: 8, label: "8 and up" },
];
const MAX_KEYWORDS = 10;
const KEYWORDS_SHOWN = 24;

const fieldClass =
	"w-full flex items-center justify-between gap-2 px-3 py-2 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm text-left cursor-pointer disabled:opacity-50";
const actionButton =
	"watch-focus inline-flex items-center gap-2 px-5 py-3 rounded-lg bg-primary text-primary-foreground font-semibold hover:opacity-90 transition cursor-pointer disabled:opacity-50";
const secondaryButton =
	"watch-focus inline-flex items-center gap-2 px-5 py-3 rounded-lg bg-muted font-semibold hover:bg-accent transition cursor-pointer disabled:opacity-50";

function Field({ label, children }: { label: string; children: ReactNode }) {
	return (
		<div className="space-y-1" style={{ minWidth: 180 }}>
			<p className="text-sm text-muted-foreground">{label}</p>
			{children}
		</div>
	);
}

// Shows what the picker is picking within, with a button that clears it.
function ContextChip({
	label,
	onClear,
}: {
	label: string;
	onClear: () => void;
}) {
	return (
		<div
			className="inline-flex items-center gap-2 rounded-full bg-primary/10 border border-primary/30 text-sm font-medium"
			style={{ padding: "4px 4px 4px 14px" }}
		>
			<span>
				Picking from <span className="text-primary">{label}</span>
			</span>
			<button
				type="button"
				onClick={onClear}
				aria-label={`Stop picking from ${label}`}
				data-tip="Clear"
				className="watch-focus watch-icon-button"
				style={{ width: 28, height: 28 }}
			>
				<X aria-hidden style={{ width: 16, height: 16 }} />
			</button>
		</div>
	);
}

// Picks titles by length, genre, mood, keywords, rating and whether they were seen, then plays or shuffles them.
// context names a genre or collection the picker was opened from, shown as a chip until cleared.
export default function WatchPicker({
	initialFilters = {},
	context = null,
	onClearContext,
}: {
	initialFilters?: PickFilters;
	context?: PickContext | null;
	onClearContext?: () => void;
}) {
	const [filters, setFilters] = useState<PickFilters>(initialFilters);
	const playCard = usePlayCard();
	const [busy, setBusy] = useState<"play" | "shuffle" | null>(null);
	const [message, setMessage] = useState<string | null>(null);

	const options = useQuery({
		queryKey: [DISCOVERY_QUERY_KEY, "picker-options"],
		queryFn: getPickerOptions,
		staleTime: 5 * 60_000,
	});
	const picks = useInfiniteQuery({
		queryKey: [DISCOVERY_QUERY_KEY, "picker", filters],
		queryFn: ({ pageParam }) => getPicks(filters, pageParam, PAGE_SIZE),
		initialPageParam: 0,
		getNextPageParam: (lastPage, pages) =>
			lastPage.more
				? pages.reduce((total, page) => total + page.items.length, 0)
				: undefined,
		staleTime: 60_000,
	});

	const set = (change: Partial<PickFilters>) =>
		setFilters((current) => ({ ...current, ...change }));

	const collections = useQuery({
		queryKey: [WATCH_QUERY_KEY, "collections"],
		queryFn: () => getWatchCollections(),
		staleTime: 60_000,
		enabled: Boolean(filters.collection),
	});
	// The genre chip holds while the genre filter still names the genre it was opened with.
	const contextLabel =
		filters.collection != null
			? (collections.data?.find(
					(entry) => entry.id === filters.collection,
				)?.name ?? "this collection")
			: context?.scope === "genre" &&
				  filters.genre?.toLowerCase() === context.value.toLowerCase()
				? filters.genre
				: null;
	const clearContext = () => {
		set(
			filters.collection != null ? { collection: null } : { genre: null },
		);
		onClearContext?.();
	};
	const keywords = filters.keywords ?? [];
	const toggleKeyword = (keyword: string) => {
		const next = keywords.includes(keyword)
			? keywords.filter((entry) => entry !== keyword)
			: [...keywords, keyword].slice(0, MAX_KEYWORDS);
		set({ keywords: next });
	};

	const start = async (mode: "play" | "shuffle") => {
		setBusy(mode);
		setMessage(null);
		await withCleanup(
			async () => {
				try {
					const cards = await shufflePicks(
						filters,
						mode === "play" ? 1 : undefined,
					);
					if (cards.length === 0)
						setMessage("Nothing that fits can play right now.");
					else playCard(cards, 0, { queue: mode === "shuffle" });
				} catch {
					setMessage("That did not start. Try again.");
				}
			},
			() => {
				setBusy(null);
			},
		);
	};

	const offeredTypes: VideoMediaType[] = options.data?.types ?? [
		"movie",
		"show",
		"anime",
	];
	const typeOptions: SelectOption<string>[] = [
		{ value: ANY, label: "Movies, shows and anime" },
		...offeredTypes.map((type) => ({
			value: type,
			label: TYPE_LABELS[type],
		})),
	];
	if (offeredTypes.includes("show") && offeredTypes.includes("anime"))
		typeOptions.push({
			value: "show,anime",
			label: TYPE_LABELS["show,anime"],
		});
	if (
		filters.mediaType &&
		!typeOptions.some((o) => o.value === filters.mediaType)
	)
		typeOptions.push({
			value: filters.mediaType,
			label: TYPE_LABELS[filters.mediaType],
		});
	const genreOptions: SelectOption<string>[] = [
		{ value: ANY, label: "Any genre" },
		...(options.data?.genres ?? []).map((genre) => ({
			value: genre,
			label: genre,
		})),
	];
	if (filters.genre && !genreOptions.some((o) => o.value === filters.genre))
		genreOptions.push({ value: filters.genre, label: filters.genre });
	const moodOptions: SelectOption<string>[] = [
		{ value: ANY, label: "Any mood" },
		...(options.data?.moods ?? []).map((mood) => ({
			value: mood.key,
			label: mood.label,
		})),
	];
	const keywordChoices = Array.from(
		new Set([
			...keywords,
			...(options.data?.keywords ?? []).slice(0, KEYWORDS_SHOWN),
		]),
	);

	const cards: Card[] = [];
	const seen = new Set<string>();
	for (const page of picks.data?.pages ?? []) {
		for (const card of page.items) {
			const key = `${card.mediaType}:${card.id}`;
			if (seen.has(key)) continue;
			seen.add(key);
			cards.push(card);
		}
	}

	return (
		<div className="space-y-8" style={{ padding: WATCH_PAGE_PADDING }}>
			<WatchPageHeader
				icon={Dices}
				title="Pick something"
				description="Narrow it down, then play one at random or shuffle everything that fits."
			/>

			<section
				aria-label="Filters"
				className="space-y-4 p-5 rounded-2xl border border-border bg-card"
			>
				{contextLabel && (
					<ContextChip label={contextLabel} onClear={clearContext} />
				)}
				<div className="flex flex-wrap gap-4">
					<Field label="Type">
						<SelectDropdown<string>
							value={filters.mediaType ?? ANY}
							options={typeOptions}
							onChange={(value) =>
								set({
									mediaType: (value ||
										null) as PickMediaType | null,
								})
							}
							className={fieldClass}
							ariaLabel="Type"
						/>
					</Field>
					<Field label="Length">
						<SelectDropdown<number>
							value={filters.maxMinutes ?? 0}
							options={LENGTH_OPTIONS}
							onChange={(value) =>
								set({ maxMinutes: value || null })
							}
							className={fieldClass}
							ariaLabel="Length"
						/>
					</Field>
					<Field label="Genre">
						<SelectDropdown<string>
							value={filters.genre ?? ANY}
							options={genreOptions}
							onChange={(value) => set({ genre: value || null })}
							className={fieldClass}
							ariaLabel="Genre"
						/>
					</Field>
					<Field label="Mood">
						<SelectDropdown<string>
							value={filters.mood ?? ANY}
							options={moodOptions}
							onChange={(value) => set({ mood: value || null })}
							className={fieldClass}
							ariaLabel="Mood"
						/>
					</Field>
					<Field label="Rating">
						<SelectDropdown<number>
							value={filters.minRating ?? 0}
							options={RATING_OPTIONS}
							onChange={(value) =>
								set({ minRating: value || null })
							}
							className={fieldClass}
							ariaLabel="Rating"
						/>
					</Field>
				</div>
				<button
					type="button"
					role="switch"
					aria-checked={filters.unseen === true}
					onClick={() => set({ unseen: !filters.unseen })}
					className="watch-focus inline-flex items-center gap-3 cursor-pointer rounded-lg"
				>
					<span
						className={`relative inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-colors ${
							filters.unseen ? "bg-primary" : "bg-muted"
						}`}
					>
						<span
							className={`inline-block h-4 w-4 transform rounded-full bg-white transition-transform ${
								filters.unseen
									? "translate-x-6"
									: "translate-x-1"
							}`}
						/>
					</span>
					Only titles this profile has not seen
				</button>
				{keywordChoices.length > 0 && (
					<div className="space-y-2">
						<p className="text-sm text-muted-foreground">Themes</p>
						<ul
							className="flex flex-wrap gap-2"
							aria-label="Themes"
						>
							{keywordChoices.map((keyword) => {
								const on = keywords.includes(keyword);
								return (
									<li key={keyword}>
										<button
											type="button"
											aria-pressed={on}
											onClick={() =>
												toggleKeyword(keyword)
											}
											className={`watch-focus px-3 py-1 rounded-full text-sm font-medium transition cursor-pointer ${
												on
													? "bg-primary text-primary-foreground"
													: "bg-muted hover:bg-accent"
											}`}
										>
											{keyword}
										</button>
									</li>
								);
							})}
						</ul>
					</div>
				)}
				<div className="flex flex-wrap items-center gap-3">
					<button
						type="button"
						onClick={() => start("play")}
						disabled={busy !== null}
						className={actionButton}
						data-spatial-default
					>
						{busy === "play" ? (
							<Loader2 className="w-5 h-5 animate-spin" />
						) : (
							<Play className="w-5 h-5" />
						)}
						Play one at random
					</button>
					<button
						type="button"
						onClick={() => start("shuffle")}
						disabled={busy !== null}
						className={secondaryButton}
					>
						{busy === "shuffle" ? (
							<Loader2 className="w-5 h-5 animate-spin" />
						) : (
							<Shuffle className="w-5 h-5" />
						)}
						Shuffle
					</button>
					{message && (
						<span className="text-sm text-destructive" role="alert">
							{message}
						</span>
					)}
				</div>
			</section>

			<section aria-label="Titles that fit" className="space-y-4">
				{picks.isPending ? (
					<Loader2 className="w-10 h-10 animate-spin text-muted-foreground" />
				) : picks.isError ? (
					<p className="text-lg text-destructive">
						The titles could not be loaded. Try again.
					</p>
				) : cards.length === 0 ? (
					<WatchEmptyState
						icon={SearchX}
						title="Nothing fits"
						text="Nothing in the library fits these filters."
					>
						<button
							type="button"
							onClick={() => setFilters({})}
							className={secondaryButton}
						>
							<X className="w-5 h-5" />
							Clear filters
						</button>
					</WatchEmptyState>
				) : (
					<>
						<div className="flex flex-wrap gap-4">
							{cards.map((card) => (
								<WatchCard
									key={`${card.mediaType}:${card.id}`}
									card={card}
									variant={cardVariantFor(card)}
									siblings={cards}
								/>
							))}
						</div>
						{picks.hasNextPage && (
							<button
								type="button"
								onClick={() => void picks.fetchNextPage()}
								disabled={picks.isFetchingNextPage}
								className={secondaryButton}
							>
								{picks.isFetchingNextPage && (
									<Loader2 className="w-5 h-5 animate-spin" />
								)}
								Show more
							</button>
						)}
					</>
				)}
			</section>
		</div>
	);
}
