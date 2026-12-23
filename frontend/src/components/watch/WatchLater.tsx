"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
	Bookmark,
	CalendarClock,
	Check,
	CircleCheck,
	Clock,
	Compass,
	Disc3,
	Download,
	Film,
	Info,
	Library,
	Loader2,
	Play,
	Plus,
	Search,
	Sparkles,
	Trash2,
	Tv,
	X,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";
import SelectDropdown, { type SelectOption } from "@/components/SelectDropdown";
import { playHref } from "@/components/player/PlayButtons";
import { usePermissions } from "@/contexts/PermissionContext";
import { apiErrorMessage } from "@/lib/apiError";
import {
	DISCOVERY_QUERY_KEY,
	getCatchupPlans,
	getLater,
	removeCatchupPlan,
	removeLaterEntry,
	type CatchupPlan,
	type LaterEntry,
} from "@/lib/api/discovery";
import { createRequest } from "@/lib/api/requests";
import {
	WATCH_QUERY_KEY,
	cardDetailHref,
	watchImageUrl,
	type DetailMediaType,
	type RequestState,
} from "@/lib/api/watch";
import { formatPlanDate, planSummary } from "./DiscoveryDetailExtras";
import WatchCard, { cardVariantFor, usePlayCard } from "./WatchCard";
import {
	WATCH_PAGE_PADDING,
	WatchEmptyState,
	WatchPageHeader,
	WatchPageMessage,
	WatchSectionHeading,
	WatchStatChip,
	watchDropdownClass,
	watchIconButton,
	watchSmallButton,
	watchSmallPrimaryButton,
	type WatchAction,
} from "./WatchPageParts";

const REQUEST_LABELS: Record<RequestState, string> = {
	pending: "Requested",
	approved: "Approved, downloading soon",
	denied: "Request declined",
	cancelled: "Request cancelled",
};

const TYPE_LABELS: Record<
	DetailMediaType,
	{ label: string; icon: LucideIcon }
> = {
	movie: { label: "Movie", icon: Film },
	show: { label: "Show", icon: Tv },
	anime: { label: "Anime", icon: Sparkles },
	album: { label: "Album", icon: Disc3 },
};

export type LaterSort =
	| "saved"
	| "savedOldest"
	| "title"
	| "releaseNewest"
	| "releaseOldest";
export type LaterAvailability = "all" | "ready" | "coming" | "notInLibrary";
type TypeFilter = "all" | DetailMediaType;

const SORT_OPTIONS: SelectOption<LaterSort>[] = [
	{ value: "saved", label: "Recently saved" },
	{ value: "savedOldest", label: "Saved first" },
	{ value: "title", label: "Title, A to Z" },
	{ value: "releaseNewest", label: "Newest release" },
	{ value: "releaseOldest", label: "Oldest release" },
];

const AVAILABILITY_OPTIONS: SelectOption<LaterAvailability>[] = [
	{ value: "all", label: "Any availability" },
	{ value: "ready", label: "Ready to play" },
	{ value: "coming", label: "Coming to the library" },
	{ value: "notInLibrary", label: "Not in library" },
];

// Saved titles take the whole width of their cell, which the poster grid sizes.
const LATER_CSS = `.later-grid .watch-card { width: 100% !important; }`;

// Posters start near the width of the Watch home rows, wide enough for the action row's
// labels, and grow to fill the row. The grid's widest size keeps a short list from
// stretching a few posters across the whole page.
const GRID_CARD_MIN = "clamp(160px, 13vw, 220px)";
const GRID_GAP = 16;
const GRID_CARD_MAX = 330;

function gridStyle(count: number) {
	return {
		gridTemplateColumns: `repeat(auto-fit, minmax(${GRID_CARD_MIN}, 1fr))`,
		columnGap: GRID_GAP,
		rowGap: 32,
		maxWidth: count * (GRID_CARD_MAX + GRID_GAP),
	};
}

const BROWSE: WatchAction = { href: "/watch", label: "Browse", icon: Compass };
const SEARCH: WatchAction = {
	href: "/watch/search",
	label: "Search",
	icon: Search,
};

const SAVED_EMPTY_TEXT =
	"Use Up Later on a title, or on a search result that is not in the library, to keep it here.";
const PLANS_EMPTY_TEXT =
	"A show with a new season on the calendar offers one on its page.";

// Where a saved title stands: ready to play, in the library without a file yet, or outside it.
export function laterAvailability(
	entry: LaterEntry,
): Exclude<LaterAvailability, "all"> {
	if (!entry.card) return "notInLibrary";
	return entry.card.playable ? "ready" : "coming";
}

function entryYear(entry: LaterEntry): number | null {
	return entry.card?.year ?? entry.year;
}

function savedTime(entry: LaterEntry): number {
	const time = entry.addedAt ? Date.parse(entry.addedAt) : NaN;
	return Number.isNaN(time) ? 0 : time;
}

// The saved titles that pass the filters, in the chosen order. Titles without a year sort last.
export function arrangeLater(
	entries: LaterEntry[],
	sort: LaterSort,
	type: TypeFilter,
	availability: LaterAvailability,
): LaterEntry[] {
	const kept = entries.filter(
		(entry) =>
			(type === "all" || entry.mediaType === type) &&
			(availability === "all" ||
				laterAvailability(entry) === availability),
	);
	const byTitle = (a: LaterEntry, b: LaterEntry) =>
		a.title.localeCompare(b.title, undefined, { sensitivity: "base" });
	const byYear = (direction: 1 | -1) => (a: LaterEntry, b: LaterEntry) => {
		const left = entryYear(a);
		const right = entryYear(b);
		if (left === right) return byTitle(a, b);
		if (left === null) return 1;
		if (right === null) return -1;
		return (left - right) * direction;
	};
	const sorted = [...kept];
	if (sort === "title") sorted.sort(byTitle);
	else if (sort === "releaseNewest") sorted.sort(byYear(-1));
	else if (sort === "releaseOldest") sorted.sort(byYear(1));
	else if (sort === "savedOldest")
		sorted.sort((a, b) => savedTime(a) - savedTime(b) || a.id - b.id);
	else sorted.sort((a, b) => savedTime(b) - savedTime(a) || b.id - a.id);
	return sorted;
}

function useInvalidate() {
	const queryClient = useQueryClient();
	return () => {
		void queryClient.invalidateQueries({ queryKey: [DISCOVERY_QUERY_KEY] });
		void queryClient.invalidateQueries({
			queryKey: [WATCH_QUERY_KEY, "home"],
		});
	};
}

function Chip({
	icon: Icon,
	tone = "muted",
	children,
}: {
	icon: LucideIcon;
	tone?: "muted" | "primary";
	children: string;
}) {
	return (
		<span
			className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-xs font-medium max-w-full ${
				tone === "primary"
					? "bg-primary/10 text-primary"
					: "bg-muted text-muted-foreground"
			}`}
		>
			<Icon className="w-3 h-3 flex-shrink-0" />
			<span className="truncate">{children}</span>
		</span>
	);
}

function StateChip({ entry }: { entry: LaterEntry }) {
	const state = laterAvailability(entry);
	if (state === "ready")
		return (
			<Chip icon={CircleCheck} tone="primary">
				Ready to play
			</Chip>
		);
	if (state === "coming") return <Chip icon={Clock}>Coming</Chip>;
	return <Chip icon={Library}>Not requested</Chip>;
}

function RemoveButton({ entry }: { entry: LaterEntry }) {
	const invalidate = useInvalidate();
	const remove = useMutation({
		meta: { inlineError: true },
		mutationFn: () => removeLaterEntry(entry.id),
		onSuccess: invalidate,
	});
	return (
		<button
			type="button"
			onClick={() => remove.mutate()}
			disabled={remove.isPending}
			className={watchIconButton}
			aria-label={`Remove ${entry.title} from Up Later`}
			title="Remove from Up Later"
		>
			{remove.isPending ? (
				<Loader2 className="w-4 h-4 animate-spin" />
			) : (
				<Trash2 className="w-4 h-4" />
			)}
		</button>
	);
}

// Short request states for the disabled button in the action slot of a title not in the library.
const REQUEST_BUTTONS: Record<
	RequestState,
	{ label: string; icon: LucideIcon }
> = {
	pending: { label: "Requested", icon: Clock },
	approved: { label: "Downloading soon", icon: Download },
	denied: { label: "Request declined", icon: X },
	cancelled: { label: "Request cancelled", icon: X },
};

// A disabled button naming the state of a title that has no action, so every card keeps one action row.
function StatusButton({ entry }: { entry: LaterEntry }) {
	const status = entry.requestStatus
		? REQUEST_BUTTONS[entry.requestStatus]
		: { label: "Not in library", icon: Library };
	const Icon = status.icon;
	return (
		<button
			type="button"
			disabled
			className={`${watchSmallButton} flex-1 min-w-0`}
			style={{ opacity: 0.7, cursor: "default" }}
		>
			<Icon className="w-4 h-4" />
			<span className="truncate">{status.label}</span>
		</button>
	);
}

function RequestButton({ entry }: { entry: LaterEntry }) {
	const invalidate = useInvalidate();
	const request = useMutation({
		meta: { inlineError: true },
		mutationFn: () =>
			createRequest({
				mediaType: entry.mediaType,
				externalId: entry.externalId ?? 0,
				title: entry.title,
				posterPath: entry.posterPath ?? undefined,
				year: entry.year ?? undefined,
			}),
		onSuccess: invalidate,
	});
	return (
		<>
			<button
				type="button"
				onClick={() => request.mutate()}
				disabled={request.isPending}
				className={`${watchSmallPrimaryButton} flex-1 min-w-0`}
				aria-label={`Request ${entry.title}`}
			>
				{request.isPending ? (
					<Loader2 className="w-4 h-4 animate-spin" />
				) : (
					<Plus className="w-4 h-4" />
				)}
				Request
			</button>
			{request.isError && (
				<p className="w-full text-sm text-destructive" role="alert">
					{apiErrorMessage(
						request.error,
						"The request was not sent.",
					)}
				</p>
			)}
		</>
	);
}

// The main action of a saved title in the library. Movies play, the rest open their page.
function OpenOrPlay({
	entry,
	cards,
}: {
	entry: LaterEntry;
	cards: NonNullable<LaterEntry["card"]>[];
}) {
	const playCard = usePlayCard();
	const card = entry.card;
	if (!card) return null;
	if (card.mediaType === "movie" && card.playable)
		return (
			<button
				type="button"
				onClick={() => playCard([card])}
				className={`${watchSmallPrimaryButton} flex-1 min-w-0`}
				aria-label={`Play ${entry.title}`}
			>
				<Play className="w-4 h-4" />
				Play
			</button>
		);
	const href = cardDetailHref(card);
	if (!href) {
		const index = cards.indexOf(card);
		return (
			<button
				type="button"
				onClick={() => playCard(cards, Math.max(index, 0))}
				className={`${watchSmallButton} flex-1 min-w-0`}
			>
				<Play className="w-4 h-4" />
				Play
			</button>
		);
	}
	return (
		<Link
			href={href}
			prefetch={false}
			className={`${watchSmallButton} flex-1 min-w-0`}
			aria-label={`Open ${entry.title}`}
		>
			<Info className="w-4 h-4" />
			Open
		</Link>
	);
}

function NotInLibraryPoster({ entry }: { entry: LaterEntry }) {
	const poster = watchImageUrl(entry.posterPath, "w342");
	const Placeholder = TYPE_LABELS[entry.mediaType]?.icon ?? Film;
	return (
		<div
			className="watch-card block rounded-xl p-1"
			tabIndex={0}
			aria-label={[entry.title, entry.year, "not in library"]
				.filter(Boolean)
				.join(", ")}
			data-card-id={`later:${entry.id}`}
		>
			<div
				className="relative w-full overflow-hidden rounded-xl bg-muted"
				style={{
					aspectRatio:
						entry.mediaType === "album" ? "1 / 1" : "2 / 3",
				}}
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
						<Placeholder className="w-10 h-10" />
					</div>
				)}
				<span className="absolute top-2 left-2 px-2 py-0.5 rounded-md text-xs font-semibold bg-black/70 text-white">
					Not in library
				</span>
			</div>
			<div className="mt-2 min-w-0 text-left">
				<p className="font-medium truncate">{entry.title}</p>
				<p className="text-sm text-muted-foreground truncate">
					{entry.requestStatus
						? REQUEST_LABELS[entry.requestStatus]
						: (entry.year ?? "Not requested")}
				</p>
			</div>
		</div>
	);
}

function LaterTile({
	entry,
	cards,
}: {
	entry: LaterEntry;
	cards: NonNullable<LaterEntry["card"]>[];
}) {
	const { canRequest } = usePermissions();
	const type = TYPE_LABELS[entry.mediaType] ?? TYPE_LABELS.movie;
	const request = entry.requestStatus;
	const mayRequest =
		!entry.card &&
		entry.externalId !== null &&
		canRequest(entry.mediaType) &&
		(request === null || request === "cancelled" || request === "denied");
	return (
		<li className="flex flex-col min-w-0" data-later-entry={entry.id}>
			{entry.card ? (
				<WatchCard
					card={entry.card}
					variant={cardVariantFor(entry.card)}
					siblings={cards}
				/>
			) : (
				<NotInLibraryPoster entry={entry} />
			)}
			<div className="flex-1 flex flex-col gap-3 px-1 mt-1">
				<div className="flex flex-wrap gap-1">
					<Chip icon={type.icon}>
						{!entry.card && entry.requestStatus && entry.year
							? `${type.label}, ${entry.year}`
							: type.label}
					</Chip>
					{/* The caption of a requested title already names its request state. */}
					{!(!entry.card && entry.requestStatus) && (
						<StateChip entry={entry} />
					)}
				</div>
				<div
					className="flex flex-wrap items-center gap-2"
					style={{ marginTop: "auto" }}
				>
					{entry.card ? (
						<OpenOrPlay entry={entry} cards={cards} />
					) : mayRequest ? (
						<RequestButton entry={entry} />
					) : (
						<StatusButton entry={entry} />
					)}
					<RemoveButton entry={entry} />
				</div>
			</div>
		</li>
	);
}

function SavedTitles({ entries }: { entries: LaterEntry[] }) {
	const [sort, setSort] = useState<LaterSort>("saved");
	const [type, setType] = useState<TypeFilter>("all");
	const [availability, setAvailability] = useState<LaterAvailability>("all");
	const typeOptions = useMemo<SelectOption<TypeFilter>[]>(() => {
		const present = new Set(entries.map((entry) => entry.mediaType));
		return [
			{ value: "all", label: "All types" },
			...(Object.keys(TYPE_LABELS) as DetailMediaType[])
				.filter((key) => present.has(key))
				.map((key) => ({
					value: key,
					label: TYPE_LABELS[key].label,
					icon: TYPE_LABELS[key].icon,
				})),
		];
	}, [entries]);
	const shown = arrangeLater(entries, sort, type, availability);
	const cards = shown.flatMap((entry) => (entry.card ? [entry.card] : []));
	const filtered = type !== "all" || availability !== "all";

	return (
		<>
			<style>{LATER_CSS}</style>
			<WatchSectionHeading
				id="later-saved"
				icon={Bookmark}
				title="Saved titles"
				count={entries.length}
			>
				{typeOptions.length > 2 && (
					<div style={{ flex: "1 1 140px", maxWidth: 190 }}>
						<SelectDropdown<TypeFilter>
							value={type}
							options={typeOptions}
							onChange={setType}
							className={watchDropdownClass}
							ariaLabel="Type"
						/>
					</div>
				)}
				<div style={{ flex: "1 1 190px", maxWidth: 250 }}>
					<SelectDropdown<LaterAvailability>
						value={availability}
						options={AVAILABILITY_OPTIONS}
						onChange={setAvailability}
						className={watchDropdownClass}
						ariaLabel="Availability"
					/>
				</div>
				<div style={{ flex: "1 1 170px", maxWidth: 220 }}>
					<SelectDropdown<LaterSort>
						value={sort}
						options={SORT_OPTIONS}
						onChange={setSort}
						className={watchDropdownClass}
						ariaLabel="Sort"
					/>
				</div>
			</WatchSectionHeading>
			{shown.length === 0 ? (
				<WatchEmptyState
					compact
					icon={Bookmark}
					title="No saved titles match"
					text="Change the type or availability to see the rest."
				>
					{filtered && (
						<button
							type="button"
							onClick={() => {
								setType("all");
								setAvailability("all");
							}}
							className={watchSmallButton}
						>
							<X className="w-4 h-4" />
							Clear filters
						</button>
					)}
				</WatchEmptyState>
			) : (
				<ul className="later-grid grid" style={gridStyle(shown.length)}>
					{shown.map((entry) => (
						<LaterTile key={entry.id} entry={entry} cards={cards} />
					))}
				</ul>
			)}
		</>
	);
}

// "Mar 4" from an ISO date, with the year when it is not this year.
function shortPlanDate(iso: string): string {
	const [year, month, day] = iso.split("-").map(Number);
	const date = new Date(year, month - 1, day);
	return date.toLocaleDateString(undefined, {
		month: "short",
		day: "numeric",
		...(year !== new Date().getFullYear() ? { year: "numeric" } : {}),
	});
}

function daysLeftLabel(daysLeft: number | null): string {
	if (daysLeft === null) return "No date set";
	if (daysLeft < 0) return "Date passed";
	if (daysLeft === 0) return "Today";
	if (daysLeft === 1) return "Tomorrow";
	return `In ${daysLeft} days`;
}

// The share of the aired run the profile has watched, from 0 to 100, or null when unknown.
export function planPercent(plan: CatchupPlan): number | null {
	if (plan.done) return 100;
	const aired = plan.episodesAired;
	if (!aired || aired <= 0) return null;
	return Math.round((Math.max(aired - plan.episodesLeft, 0) / aired) * 100);
}

function PlanStatus({ plan }: { plan: CatchupPlan }) {
	const [Icon, text] = plan.done
		? [CircleCheck, "All caught up"]
		: plan.dueToday > 0
			? [
					Clock,
					plan.dueToday === 1
						? "1 due today"
						: `${plan.dueToday} due today`,
				]
			: plan.daysLeft !== null && plan.daysLeft <= 0
				? [CalendarClock, "Date passed"]
				: [Check, "On track"];
	return (
		<span className="absolute top-2 right-2 inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-semibold bg-black/70 text-white">
			<Icon className="w-3.5 h-3.5" />
			{text}
		</span>
	);
}

function PlanFigure({ label, value }: { label: string; value: string }) {
	return (
		<div className="min-w-0 p-3 rounded-xl bg-muted">
			<p className="text-xs text-muted-foreground">{label}</p>
			<p className="font-semibold tabular-nums">{value}</p>
		</div>
	);
}

function PlanCard({ plan }: { plan: CatchupPlan }) {
	const invalidate = useInvalidate();
	const remove = useMutation({
		meta: { inlineError: true },
		mutationFn: () => removeCatchupPlan(plan.seriesType, plan.seriesId),
		onSuccess: invalidate,
	});
	const next = plan.nextEpisodes[0];
	const backdrop = watchImageUrl(
		plan.backdropPath ?? plan.posterPath,
		"w780",
	);
	const poster = watchImageUrl(plan.posterPath, "w185");
	const percent = planPercent(plan);
	const watched =
		plan.episodesAired !== undefined
			? Math.max(plan.episodesAired - plan.episodesLeft, 0)
			: null;
	const detail = `/watch/${plan.seriesType}/${plan.seriesId}`;
	const pace =
		plan.done || plan.perDay <= 0
			? "No pace set"
			: plan.perDay === 1
				? "1 a day"
				: `${plan.perDay} a day`;

	return (
		<li
			className="flex flex-col rounded-2xl overflow-hidden bg-card border border-border"
			aria-label={plan.title}
		>
			<Link
				href={detail}
				prefetch={false}
				className="watch-focus relative block bg-muted"
				style={{ aspectRatio: "21 / 9" }}
				aria-label={`Open ${plan.title}`}
			>
				{backdrop ? (
					// eslint-disable-next-line @next/next/no-img-element -- series artwork from the metadata provider
					<img
						src={backdrop}
						alt=""
						loading="lazy"
						className="absolute inset-0 w-full h-full object-cover"
					/>
				) : (
					<div className="absolute inset-0 flex items-center justify-center text-muted-foreground">
						<Tv className="w-10 h-10" />
					</div>
				)}
				<div
					className="absolute inset-0"
					style={{
						background:
							"linear-gradient(to top, rgba(10, 10, 10, 0.95) 0%, rgba(10, 10, 10, 0.45) 55%, rgba(10, 10, 10, 0.05) 100%)",
					}}
				/>
				<PlanStatus plan={plan} />
				<div className="absolute left-4 right-4 bottom-4 flex items-end gap-4">
					{poster && (
						<div
							className="relative flex-shrink-0 overflow-hidden rounded-lg bg-muted shadow-xl hidden md:block"
							style={{ width: 64, aspectRatio: "2 / 3" }}
						>
							{/* eslint-disable-next-line @next/next/no-img-element -- series poster from the metadata provider */}
							<img
								src={poster}
								alt=""
								loading="lazy"
								className="absolute inset-0 w-full h-full object-cover"
							/>
						</div>
					)}
					<div className="min-w-0 text-white">
						<p className="text-xl font-semibold truncate">
							{plan.title}
						</p>
						<p className="text-sm text-white/85 truncate">
							{plan.premiere
								? `Season ${plan.premiere.season} starts ${formatPlanDate(plan.premiere.date)}`
								: "Catch-up plan"}
						</p>
					</div>
				</div>
			</Link>
			<div className="flex-1 flex flex-col gap-4 p-5">
				<div className="space-y-2">
					<div className="flex items-center justify-between gap-3 text-sm">
						<span className="font-medium">
							{watched !== null && plan.episodesAired
								? `${watched} of ${plan.episodesAired} episodes watched`
								: planSummary(plan)}
						</span>
						{percent !== null && (
							<span className="text-muted-foreground tabular-nums">
								{percent}%
							</span>
						)}
					</div>
					<div
						className="w-full h-2 rounded-full bg-muted overflow-hidden"
						role="progressbar"
						aria-label={`${plan.title} watched`}
						aria-valuemin={0}
						aria-valuemax={100}
						aria-valuenow={percent ?? undefined}
					>
						<div
							className="h-full rounded-full bg-primary"
							style={{ width: `${percent ?? 0}%` }}
						/>
					</div>
				</div>
				<div
					className="grid gap-2"
					style={{ gridTemplateColumns: "repeat(3, minmax(0, 1fr))" }}
				>
					<PlanFigure
						label="Episodes left"
						value={String(plan.episodesLeft)}
					/>
					<PlanFigure label="Pace" value={pace} />
					<PlanFigure
						label={daysLeftLabel(plan.daysLeft)}
						value={
							plan.targetDate
								? shortPlanDate(plan.targetDate)
								: "Not set"
						}
					/>
				</div>
				<div className="space-y-1 text-sm text-muted-foreground">
					<p>
						{plan.targetDate
							? `Finish by ${formatPlanDate(plan.targetDate)}. `
							: ""}
						{planSummary(plan)}
					</p>
					{!plan.done && (
						<p>
							{plan.dueToday > 0
								? plan.dueToday === 1
									? "1 episode due today."
									: `${plan.dueToday} episodes due today.`
								: "Nothing due today."}
							{plan.missingFiles > 0
								? ` ${plan.missingFiles} of the episodes left have no file yet.`
								: ""}
						</p>
					)}
				</div>
				{next && !plan.done && (
					<div className="flex items-center gap-3 p-3 rounded-xl bg-muted">
						<span className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
							Up next
						</span>
						<span className="min-w-0 truncate font-medium">
							{next.code}
							{next.title ? ` · ${next.title}` : ""}
						</span>
					</div>
				)}
				<div
					className="flex flex-wrap items-center gap-2"
					style={{ marginTop: "auto" }}
				>
					{next && !plan.done && (
						<Link
							href={playHref(next.mediaType, next.id)}
							prefetch={false}
							className={watchSmallPrimaryButton}
							aria-label={`Play ${plan.title} ${next.code}`}
						>
							<Play className="w-4 h-4" />
							{next.code}
						</Link>
					)}
					<Link
						href={detail}
						prefetch={false}
						className={watchSmallButton}
					>
						<Info className="w-4 h-4" />
						Open show
					</Link>
					<button
						type="button"
						onClick={() => remove.mutate()}
						disabled={remove.isPending}
						className={`${watchSmallButton} ml-auto`}
						aria-label={`Remove the catch-up plan of ${plan.title}`}
					>
						{remove.isPending ? (
							<Loader2 className="w-4 h-4 animate-spin" />
						) : (
							<Trash2 className="w-4 h-4" />
						)}
						Remove
					</button>
				</div>
				{remove.isError && (
					<p className="text-sm text-destructive" role="alert">
						{apiErrorMessage(
							remove.error,
							"The plan did not change.",
						)}
					</p>
				)}
			</div>
		</li>
	);
}

function Plans({ plans }: { plans: CatchupPlan[] }) {
	return (
		<>
			<WatchSectionHeading
				id="later-plans"
				icon={CalendarClock}
				title="Catch-up plans"
				count={plans.length}
			/>
			<ul
				className="grid gap-5"
				style={{
					gridTemplateColumns:
						"repeat(auto-fill, minmax(min(100%, 440px), 1fr))",
				}}
			>
				{plans.map((plan) => (
					<PlanCard
						key={`${plan.seriesType}:${plan.seriesId}`}
						plan={plan}
					/>
				))}
			</ul>
		</>
	);
}

function BothEmpty() {
	const tiles: { icon: LucideIcon; title: string; text: string }[] = [
		{ icon: Bookmark, title: "Saved titles", text: SAVED_EMPTY_TEXT },
		{
			icon: CalendarClock,
			title: "Catch-up plans",
			text: PLANS_EMPTY_TEXT,
		},
	];
	return (
		<WatchEmptyState
			icon={Bookmark}
			title="Nothing saved yet"
			text="Keep titles for later and plan to finish a show before its next season starts."
			actions={[BROWSE, SEARCH]}
		>
			<ul
				className="grid gap-4 mt-6 w-full text-left"
				style={{
					maxWidth: 760,
					gridTemplateColumns:
						"repeat(auto-fit, minmax(min(100%, 280px), 1fr))",
				}}
			>
				{tiles.map((tile) => (
					<li
						key={tile.title}
						className="flex gap-4 p-5 rounded-2xl border border-border bg-card"
					>
						<tile.icon className="w-6 h-6 flex-shrink-0 text-primary" />
						<div className="space-y-1">
							<p className="font-semibold">{tile.title}</p>
							<p className="text-sm text-muted-foreground">
								{tile.text}
							</p>
						</div>
					</li>
				))}
			</ul>
		</WatchEmptyState>
	);
}

export default function WatchLater() {
	const later = useQuery({
		queryKey: [DISCOVERY_QUERY_KEY, "later"],
		queryFn: getLater,
		staleTime: 30_000,
	});
	const plans = useQuery({
		queryKey: [DISCOVERY_QUERY_KEY, "catchup-plans"],
		queryFn: getCatchupPlans,
		staleTime: 30_000,
	});
	const entries = later.data ?? [];
	const planList = plans.data ?? [];
	const loading = later.isPending || plans.isPending;
	const bothEmpty =
		!loading &&
		!later.isError &&
		!plans.isError &&
		entries.length === 0 &&
		planList.length === 0;
	const inLibrary = entries.filter((entry) => entry.card).length;

	return (
		<div style={{ padding: WATCH_PAGE_PADDING }}>
			<WatchPageHeader
				icon={Bookmark}
				title="Up Later"
				description="Titles saved for later and plans to catch up before a new season."
			>
				{!loading && !bothEmpty && (
					<>
						<WatchStatChip icon={Bookmark}>
							{entries.length === 1
								? "1 saved"
								: `${entries.length} saved`}
						</WatchStatChip>
						<WatchStatChip icon={Library}>
							{`${inLibrary} in the library`}
						</WatchStatChip>
						<WatchStatChip icon={CalendarClock}>
							{planList.length === 1
								? "1 plan"
								: `${planList.length} plans`}
						</WatchStatChip>
					</>
				)}
			</WatchPageHeader>
			{loading ? (
				<WatchPageMessage>
					<Loader2 className="w-10 h-10 animate-spin text-muted-foreground" />
				</WatchPageMessage>
			) : bothEmpty ? (
				<BothEmpty />
			) : (
				<div className="space-y-10">
					<section aria-label="Up Later">
						{later.isError ? (
							<p className="text-lg text-destructive">
								Up Later could not be loaded.
							</p>
						) : entries.length === 0 ? (
							<>
								<WatchSectionHeading
									id="later-saved"
									icon={Bookmark}
									title="Saved titles"
									count={0}
								/>
								<WatchEmptyState
									compact
									icon={Bookmark}
									title="Nothing saved yet"
									text={SAVED_EMPTY_TEXT}
									actions={[SEARCH]}
								/>
							</>
						) : (
							<SavedTitles entries={entries} />
						)}
					</section>
					<section aria-label="Catch-up plans">
						{plans.isError ? (
							<p className="text-lg text-destructive">
								The plans could not be loaded.
							</p>
						) : planList.length === 0 ? (
							<>
								<WatchSectionHeading
									id="later-plans"
									icon={CalendarClock}
									title="Catch-up plans"
									count={0}
								/>
								<WatchEmptyState
									compact
									icon={CalendarClock}
									title="No plans yet"
									text={PLANS_EMPTY_TEXT}
									actions={[BROWSE]}
								/>
							</>
						) : (
							<Plans plans={planList} />
						)}
					</section>
				</div>
			)}
		</div>
	);
}
