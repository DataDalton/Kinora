"use client";

import {
	useEffect,
	useRef,
	useState,
	type ReactNode,
	type RefObject,
} from "react";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import {
	Loader2,
	SlidersHorizontal,
	Tag,
	X,
	type LucideIcon,
} from "lucide-react";
import SelectDropdown, { type SelectOption } from "@/components/SelectDropdown";
import {
	BROWSE_QUERY_KEY,
	EMPTY_FILTERS,
	SECTION_FILTERS,
	activeFilters,
	BROWSE_PAGE_SIZE,
	getBrowseOptions,
	getBrowsePage,
	type BrowseFilters,
	type BrowseOptions,
	type BrowseSection,
	type BrowseSort,
	type PictureFilter,
	type RuntimeBand,
	type SeriesKind,
	type SeriesStatus,
	type WatchState,
} from "@/lib/api/watchBrowse";
import type { WatchCard as Card } from "@/lib/api/watch";
import WatchCard, { cardVariantFor } from "./WatchCard";
import WatchBrowseBanner from "./WatchBrowseBanner";
import {
	WatchEmptyState,
	watchDropdownClass,
	watchSmallButton,
} from "./WatchPageParts";
import { PickSomethingLink, ShuffleButton } from "./WatchRow";
import { useBrowseSettings, type BrowseLink } from "./useBrowseSettings";

// The browse pages of Watch mode. Every movie, or every show and anime, or every album, in one
// grid that loads more as it scrolls, with a sort and filters kept per profile.

export interface BrowseSettings extends BrowseFilters {
	sort: BrowseSort;
}

const DEFAULT_SETTINGS: BrowseSettings = { sort: "added", ...EMPTY_FILTERS };

const SORT_OPTIONS: SelectOption<BrowseSort>[] = [
	{ value: "added", label: "Recently added" },
	{ value: "title", label: "Title" },
	{ value: "yearDesc", label: "Newest release" },
	{ value: "year", label: "Oldest release" },
	{ value: "rating", label: "Highest rated" },
];

const RATING_OPTIONS: SelectOption<number | "">[] = [
	{ value: "", label: "Any rating" },
	...[8, 7, 6, 5].map((rating) => ({
		value: rating,
		label: `Rated ${rating} and up`,
	})),
];

const RUNTIME_OPTIONS: SelectOption<RuntimeBand | "">[] = [
	{ value: "", label: "Any length" },
	{ value: "short", label: "Under 90 min" },
	{ value: "standard", label: "90 to 150 min" },
	{ value: "long", label: "Over 150 min" },
];

const STATUS_OPTIONS: SelectOption<SeriesStatus | "">[] = [
	{ value: "", label: "Airing or ended" },
	{ value: "continuing", label: "Still airing" },
	{ value: "ended", label: "Ended" },
];

const KIND_OPTIONS: SelectOption<SeriesKind | "">[] = [
	{ value: "", label: "Shows and anime" },
	{ value: "show", label: "Shows" },
	{ value: "anime", label: "Anime" },
];

const PICTURE_OPTIONS: SelectOption<PictureFilter | "">[] = [
	{ value: "", label: "Any picture" },
	{ value: "4k", label: "4K" },
	{ value: "hdr", label: "HDR" },
	{ value: "dv", label: "Dolby Vision" },
];

function watchStateOptions(
	section: BrowseSection,
): SelectOption<WatchState | "">[] {
	return [
		{ value: "", label: section === "movies" ? "All movies" : "All shows" },
		{ value: "unwatched", label: "Unwatched" },
		{ value: "inProgress", label: "In progress" },
		{ value: "watched", label: "Watched" },
	];
}

// Two controls fit side by side on a phone.
const CONTROL_WIDTH = { width: "min(180px, calc(50% - 6px))" };

// Padding of the content under a banner, which already clears the top bar.
export const WATCH_CONTENT_PADDING = "8px var(--watch-gutter) 48px";

// Address settings of the browse pages. ?genre=Action shows that genre alone and ?sort=added
// sorts by a key. Either one clears the other filters first.
export const BROWSE_LINK: BrowseLink<BrowseSettings> = {
	keys: ["genre", "sort"],
	read: (params) => {
		const genre = params.get("genre")?.trim();
		const sort = SORT_OPTIONS.find(
			(option) => option.value === params.get("sort"),
		)?.value;
		if (!genre && !sort) return null;
		return {
			...EMPTY_FILTERS,
			...(genre ? { genres: [genre] } : {}),
			...(sort ? { sort } : {}),
		};
	},
};

export function hasFilters(
	section: BrowseSection,
	filters: BrowseFilters,
): boolean {
	return Object.keys(activeFilters(section, filters)).length > 0;
}

// One filter dropdown, where the empty value stands for no filter.
function FilterSelect<T extends string | number>({
	value,
	options,
	onChange,
	label,
}: {
	value: T | null;
	options: SelectOption<T | "">[];
	onChange: (value: T | null) => void;
	label: string;
}) {
	return (
		<div style={CONTROL_WIDTH}>
			<SelectDropdown<T | "">
				value={value ?? ""}
				options={options}
				onChange={(next) => onChange(next === "" ? null : (next as T))}
				className={watchDropdownClass}
				ariaLabel={label}
				placeholder={options[0]?.label}
			/>
		</div>
	);
}

// Every genre of the section as a chip. Several can be chosen, and an item with any of them matches.
export function GenreChips({
	options,
	selected,
	onChange,
}: {
	options: BrowseOptions | undefined;
	selected: string[];
	onChange: (genres: string[]) => void;
}) {
	const genres = options?.genres ?? [];
	if (genres.length === 0)
		return (
			<p className="text-sm text-muted-foreground">
				No genres are listed for anything here yet.
			</p>
		);
	const chosen = new Set(selected.map((genre) => genre.toLowerCase()));
	const toggle = (name: string) => {
		const key = name.toLowerCase();
		onChange(
			chosen.has(key)
				? selected.filter((genre) => genre.toLowerCase() !== key)
				: [...selected, name],
		);
	};
	return (
		<div className="flex flex-wrap gap-2" role="group" aria-label="Genres">
			{genres.map((genre) => {
				const active = chosen.has(genre.name.toLowerCase());
				return (
					<button
						key={genre.name}
						type="button"
						aria-pressed={active}
						onClick={() => toggle(genre.name)}
						className={`watch-focus inline-flex items-center gap-2 px-3 py-1.5 rounded-full text-sm font-medium transition cursor-pointer ${
							active
								? "bg-primary text-primary-foreground"
								: "bg-muted hover:bg-accent"
						}`}
					>
						{genre.name}
						<span
							className={
								active
									? "tabular-nums"
									: "tabular-nums text-muted-foreground"
							}
						>
							{genre.count}
						</span>
					</button>
				);
			})}
		</div>
	);
}

// The sort and filter bar. Each section offers the filters SECTION_FILTERS lists.
function BrowseControls({
	section,
	settings,
	options,
	onChange,
	trailing,
}: {
	section: BrowseSection;
	settings: BrowseSettings;
	options: BrowseOptions | undefined;
	onChange: (changes: Partial<BrowseSettings>) => void;
	trailing?: ReactNode;
}) {
	const [genresOpen, setGenresOpen] = useState(settings.genres.length > 0);
	const offered = new Set(SECTION_FILTERS[section]);
	const sortOptions =
		section !== "albums"
			? SORT_OPTIONS
			: SORT_OPTIONS.filter((option) => option.value !== "rating");
	const decadeOptions: SelectOption<number | "">[] = [
		{ value: "", label: "Any decade" },
		...(options?.decades ?? [])
			.slice()
			.reverse()
			.map((decade) => ({ value: decade, label: `${decade}s` })),
	];
	const ageOptions: SelectOption<number | "">[] = [
		{ value: "", label: "Any age rating" },
		...(options?.ageRatings ?? []).map((rating) => ({
			value: rating.age,
			label: `${rating.label ?? `Age ${rating.age}`} and under`,
		})),
	];
	const filtered = hasFilters(section, settings);

	return (
		<div className="space-y-4 mb-8">
			<div className="flex flex-wrap items-center gap-3">
				<div style={CONTROL_WIDTH}>
					<SelectDropdown
						value={settings.sort}
						options={sortOptions}
						onChange={(sort) => onChange({ sort })}
						className={watchDropdownClass}
						ariaLabel="Sort by"
					/>
				</div>
				<button
					type="button"
					onClick={() => setGenresOpen((open) => !open)}
					aria-expanded={genresOpen}
					className={watchSmallButton}
				>
					<SlidersHorizontal className="w-4 h-4" />
					{settings.genres.length > 0
						? `Genres (${settings.genres.length})`
						: "Genres"}
				</button>
				{offered.has("watch") && (
					<FilterSelect
						value={settings.watch}
						options={watchStateOptions(section)}
						onChange={(watch) => onChange({ watch })}
						label="Watch state"
					/>
				)}
				{offered.has("kind") && (
					<FilterSelect
						value={settings.kind}
						options={KIND_OPTIONS}
						onChange={(kind) => onChange({ kind })}
						label="Type"
					/>
				)}
				{offered.has("status") && (
					<FilterSelect
						value={settings.status}
						options={STATUS_OPTIONS}
						onChange={(status) => onChange({ status })}
						label="Status"
					/>
				)}
				{offered.has("minRating") && (
					<FilterSelect
						value={settings.minRating}
						options={RATING_OPTIONS}
						onChange={(minRating) => onChange({ minRating })}
						label="Rating"
					/>
				)}
				{offered.has("runtime") && (
					<FilterSelect
						value={settings.runtime}
						options={RUNTIME_OPTIONS}
						onChange={(runtime) => onChange({ runtime })}
						label="Runtime"
					/>
				)}
				{offered.has("maxAge") && (
					<FilterSelect
						value={settings.maxAge}
						options={ageOptions}
						onChange={(maxAge) => onChange({ maxAge })}
						label="Age rating"
					/>
				)}
				{offered.has("picture") && (
					<FilterSelect
						value={settings.picture}
						options={PICTURE_OPTIONS}
						onChange={(picture) => onChange({ picture })}
						label="Picture"
					/>
				)}
				{offered.has("decade") && (
					<FilterSelect
						value={settings.decade}
						options={decadeOptions}
						onChange={(decade) => onChange({ decade })}
						label="Decade"
					/>
				)}
				{filtered && (
					<button
						type="button"
						onClick={() => onChange(EMPTY_FILTERS)}
						className={watchSmallButton}
					>
						<X className="w-4 h-4" />
						Clear filters
					</button>
				)}
				{trailing && <div className="ml-auto">{trailing}</div>}
			</div>
			{genresOpen && (
				<GenreChips
					options={options}
					selected={settings.genres}
					onChange={(genres) => onChange({ genres })}
				/>
			)}
		</div>
	);
}

// Calls onEnd when the element comes near the viewport, for loading the next page of a grid.
export function useLoadMore(
	enabled: boolean,
	onEnd: () => void,
): RefObject<HTMLDivElement | null> {
	const sentinelRef = useRef<HTMLDivElement>(null);
	const onEndRef = useRef(onEnd);
	useEffect(() => {
		onEndRef.current = onEnd;
	});
	useEffect(() => {
		const sentinel = sentinelRef.current;
		if (
			!sentinel ||
			!enabled ||
			typeof IntersectionObserver === "undefined"
		)
			return;
		const observer = new IntersectionObserver(
			(entries) => {
				if (entries.some((entry) => entry.isIntersecting))
					onEndRef.current();
			},
			{ rootMargin: "0px 0px 800px 0px" },
		);
		observer.observe(sentinel);
		return () => observer.disconnect();
	}, [enabled]);
	return sentinelRef;
}

export function LoadMoreSentinel({
	sentinelRef,
	loading,
}: {
	sentinelRef: RefObject<HTMLDivElement | null>;
	loading: boolean;
}) {
	return (
		<div
			ref={sentinelRef}
			className="flex items-center justify-center py-8"
			data-spatial-skip
		>
			{loading && (
				<Loader2 className="w-8 h-8 animate-spin text-muted-foreground" />
			)}
		</div>
	);
}

export function countLabel(
	total: number | null | undefined,
	singular: string,
	plural: string,
): string | undefined {
	if (total === null || total === undefined) return undefined;
	return `${total.toLocaleString()} ${total === 1 ? singular : plural}`;
}

// The grid of a section with its sort and filters. artistId limits albums to one artist.
export function BrowseGrid({
	section,
	settings,
	onChange,
	artistId = null,
	keyword = null,
	emptyIcon,
	noun,
	onTotal,
	trailing,
	showCount = false,
}: {
	section: BrowseSection;
	settings: BrowseSettings;
	onChange: (changes: Partial<BrowseSettings>) => void;
	artistId?: number | null;
	keyword?: string | null;
	emptyIcon: LucideIcon;
	noun: { singular: string; plural: string };
	onTotal?: (total: number | null, artistName: string | null) => void;
	trailing?: ReactNode;
	// Shows how many items match at the end of the filter bar.
	showCount?: boolean;
}) {
	const { sort, ...filters } = settings;
	const options = useQuery({
		queryKey: [BROWSE_QUERY_KEY, "options", section],
		queryFn: () => getBrowseOptions(section),
		staleTime: 60_000,
	});
	const sent = activeFilters(section, filters);
	const query = useInfiniteQuery({
		queryKey: [BROWSE_QUERY_KEY, section, sort, sent, artistId, keyword],
		queryFn: ({ pageParam }) =>
			getBrowsePage(
				section,
				sort,
				filters,
				pageParam,
				artistId,
				BROWSE_PAGE_SIZE,
				keyword,
			),
		initialPageParam: 0,
		getNextPageParam: (lastPage, pages) =>
			lastPage.more
				? pages.reduce((count, page) => count + page.items.length, 0)
				: undefined,
		staleTime: 30_000,
	});
	const { hasNextPage, isFetchingNextPage, fetchNextPage } = query;
	const sentinelRef = useLoadMore(Boolean(hasNextPage), () => {
		if (!isFetchingNextPage) void fetchNextPage();
	});

	const firstPage = query.data?.pages[0];
	const total = firstPage?.total ?? null;
	const artistName = firstPage?.artistName ?? null;
	useEffect(() => {
		onTotal?.(total, artistName);
	}, [onTotal, total, artistName]);

	const cards: Card[] = [];
	const seen = new Set<string>();
	for (const page of query.data?.pages ?? []) {
		for (const card of page.items) {
			const key = `${card.mediaType}:${card.id}`;
			if (seen.has(key)) continue;
			seen.add(key);
			cards.push(card);
		}
	}

	let body: ReactNode;
	if (query.isPending) {
		body = (
			<div className="flex justify-center py-24">
				<Loader2 className="w-12 h-12 animate-spin text-muted-foreground" />
			</div>
		);
	} else if (query.isError) {
		body = (
			<WatchEmptyState
				compact
				icon={emptyIcon}
				title={`The ${noun.plural} could not be loaded`}
				text="Check the connection and try again."
			/>
		);
	} else if (cards.length === 0) {
		body =
			hasFilters(section, filters) || keyword ? (
				<WatchEmptyState
					compact
					icon={emptyIcon}
					title={`No ${noun.plural} match these filters`}
					text="Clear a filter or two to see more."
				/>
			) : (
				<WatchEmptyState
					compact
					icon={emptyIcon}
					title={`No ${noun.plural} to play yet`}
					text={`${noun.plural[0].toUpperCase()}${noun.plural.slice(1)} show up here once their files are in the library.`}
				/>
			);
	} else {
		body = (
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
				{hasNextPage && (
					<LoadMoreSentinel
						sentinelRef={sentinelRef}
						loading={isFetchingNextPage}
					/>
				)}
			</>
		);
	}

	// The banner states the library total, so the count shows only while the list is narrowed.
	const narrowed =
		hasFilters(section, filters) || Boolean(keyword) || artistId !== null;
	const count =
		showCount && narrowed
			? countLabel(total, noun.singular, noun.plural)
			: undefined;
	return (
		<>
			<BrowseControls
				section={section}
				settings={settings}
				options={options.data}
				onChange={onChange}
				trailing={
					count || trailing ? (
						<div className="flex flex-wrap items-center gap-3">
							{trailing}
							{count && (
								<span className="text-sm text-muted-foreground tabular-nums">
									{count}
								</span>
							)}
						</div>
					) : undefined
				}
			/>
			{body}
		</>
	);
}

// The keyword a detail page's keyword chip links with, read once from the address. Undefined
// until it was read, so the grid asks for the filtered page first.
function useLinkedKeyword(): [string | null | undefined, () => void] {
	const [keyword, setKeyword] = useState<string | null | undefined>(
		undefined,
	);
	useEffect(() => {
		const value = new URL(window.location.href).searchParams
			.get("keyword")
			?.trim();
		setKeyword(value || null);
	}, []);
	const clear = () => {
		const url = new URL(window.location.href);
		url.searchParams.delete("keyword");
		window.history.replaceState(
			null,
			"",
			`${url.pathname}${url.search}${url.hash}`,
		);
		setKeyword(null);
	};
	return [keyword, clear];
}

// A whole browse page, Movies or Shows.
export default function WatchBrowse({
	section,
	title,
	icon,
	noun,
	shuffleTypes,
}: {
	section: "movies" | "shows";
	title: string;
	icon: LucideIcon;
	noun: { singular: string; plural: string };
	shuffleTypes: string;
}) {
	const [settings, update] = useBrowseSettings<BrowseSettings>(
		section,
		DEFAULT_SETTINGS,
		BROWSE_LINK,
	);
	const onlyGenre = settings.genres.length === 1 ? settings.genres[0] : null;
	const [keyword, clearKeyword] = useLinkedKeyword();

	return (
		<div>
			<WatchBrowseBanner section={section} title={title} />
			<div style={{ padding: WATCH_CONTENT_PADDING }}>
				{keyword && (
					<div className="flex flex-wrap items-center gap-3 mb-4">
						<span className="inline-flex items-center gap-2 text-lg font-semibold">
							<Tag className="w-5 h-5 text-primary" />
							{`Tagged ${keyword}`}
						</span>
						<button
							type="button"
							onClick={clearKeyword}
							className={watchSmallButton}
						>
							<X className="w-4 h-4" />
							{`Every ${noun.singular}`}
						</button>
					</div>
				)}
				{keyword !== undefined && (
					<BrowseGrid
						section={section}
						settings={settings}
						keyword={keyword}
						onChange={update}
						emptyIcon={icon}
						noun={noun}
						showCount
						trailing={
							<>
								{onlyGenre && (
									<PickSomethingLink
										scope="genre"
										value={onlyGenre}
										mediaType={shuffleTypes}
										label={`Pick something from ${onlyGenre}`}
									/>
								)}
								<ShuffleButton
									scope="library"
									mediaType={shuffleTypes}
									label={`Shuffle ${title.toLowerCase()}`}
								/>
							</>
						}
					/>
				)}
			</div>
		</div>
	);
}
