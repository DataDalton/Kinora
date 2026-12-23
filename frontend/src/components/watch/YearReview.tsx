"use client";

import { useState, type ReactNode } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
	CalendarDays,
	Check,
	Clapperboard,
	Clock,
	Compass,
	Copy,
	Film,
	Headphones,
	Lock,
	Loader2,
	Mic2,
	Music2,
	Search,
	Share2,
	Sparkles,
	Tags,
	Tv,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";
import SelectDropdown from "@/components/SelectDropdown";
import { apiErrorMessage } from "@/lib/apiError";
import {
	DISCOVERY_QUERY_KEY,
	getSharedReview,
	getYearReview,
	shareYearReview,
	sharedReviewPath,
	type ReviewTitle,
	type YearReview as Review,
} from "@/lib/api/discovery";
import { watchImageUrl } from "@/lib/api/watch";
import {
	WATCH_PAGE_PADDING,
	WatchEmptyState,
	WatchPageMessage,
	watchDropdownClass,
	watchSmallButton,
	type WatchAction,
} from "./WatchPageParts";

const MONTHS = [
	"Jan",
	"Feb",
	"Mar",
	"Apr",
	"May",
	"Jun",
	"Jul",
	"Aug",
	"Sep",
	"Oct",
	"Nov",
	"Dec",
];
const MONTH_NAMES = [
	"January",
	"February",
	"March",
	"April",
	"May",
	"June",
	"July",
	"August",
	"September",
	"October",
	"November",
	"December",
];

// Titles in the top lists below which the page counts as having little to show yet.
const FEW_TITLES = 2;

const BROWSE: WatchAction = { href: "/watch", label: "Browse", icon: Compass };
const SEARCH: WatchAction = {
	href: "/watch/search",
	label: "Search",
	icon: Search,
};

const cardClass = "rounded-2xl border border-border bg-card p-5";

export function formatHours(hours: number): string {
	if (hours <= 0) return "0 hours";
	if (hours < 1) return `${Math.round(hours * 60)} minutes`;
	return hours === 1 ? "1 hour" : `${hours} hours`;
}

function plural(count: number, one: string, many: string): string {
	return count === 1 ? `1 ${one}` : `${count} ${many}`;
}

function SectionTitle({
	icon: Icon,
	children,
}: {
	icon: LucideIcon;
	children: ReactNode;
}) {
	return (
		<h2
			className="font-semibold inline-flex items-center gap-3 mb-5"
			style={{ fontSize: "clamp(1.25rem, 1.8vw, 1.75rem)" }}
		>
			<Icon className="w-6 h-6 text-primary" />
			{children}
		</h2>
	);
}

function Stat({
	icon: Icon,
	label,
	value,
}: {
	icon: LucideIcon;
	label: string;
	value: string;
}) {
	return (
		<div className={`${cardClass} flex flex-col gap-3`}>
			<p className="flex items-center gap-2 text-sm text-muted-foreground">
				<span
					className="inline-flex items-center justify-center flex-shrink-0 rounded-lg bg-primary/10 text-primary"
					style={{ width: 32, height: 32 }}
					aria-hidden
				>
					<Icon className="w-4 h-4" />
				</span>
				{label}
			</p>
			<p
				className="font-bold tabular-nums"
				style={{
					fontSize: "clamp(1.5rem, 2vw, 2.25rem)",
					lineHeight: 1.15,
					overflowWrap: "break-word",
				}}
			>
				{value}
			</p>
		</div>
	);
}

// The top shows or movies as one ranked row of equal posters, scrolling sideways when the row is narrow.
function TitleList({
	label,
	icon,
	titles,
}: {
	label: string;
	icon: LucideIcon;
	titles: ReviewTitle[];
}) {
	if (titles.length === 0) return null;
	return (
		<section aria-label={label} className={cardClass}>
			<SectionTitle icon={icon}>{label}</SectionTitle>
			<ol
				className="grid gap-4 overflow-x-auto"
				style={{
					gridAutoFlow: "column",
					gridAutoColumns: "minmax(250px, 1fr)",
				}}
			>
				{titles.map((title, index) => {
					const poster = watchImageUrl(title.posterPath, "w342");
					const Placeholder = title.mediaType === "movie" ? Film : Tv;
					return (
						<li
							key={`${title.mediaType}:${title.id}`}
							className="min-w-0"
						>
							<Link
								href={`/watch/${title.mediaType}/${title.id}`}
								prefetch={false}
								className="watch-card flex items-center justify-center gap-4 rounded-xl p-2"
								aria-label={title.title}
							>
								<div
									className="relative flex-shrink-0 overflow-hidden rounded-xl bg-muted"
									style={{
										width: "clamp(88px, 7.5vw, 160px)",
										aspectRatio: "2 / 3",
									}}
								>
									{poster ? (
										// eslint-disable-next-line @next/next/no-img-element -- poster from TMDB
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
								</div>
								<div
									className="min-w-0 text-left"
									style={{ flex: "0 1 220px" }}
								>
									<p
										className="font-bold tabular-nums text-primary"
										style={{
											fontSize:
												"clamp(2rem, 2.6vw, 3rem)",
											lineHeight: 1,
										}}
										aria-hidden
									>
										{index + 1}
									</p>
									<p
										className="mt-2 font-semibold"
										style={{ overflowWrap: "break-word" }}
									>
										{title.title}
									</p>
									<p className="text-sm text-muted-foreground">
										{formatHours(title.hours)}
									</p>
									{title.episodes ? (
										<p className="text-sm text-muted-foreground">
											{plural(
												title.episodes,
												"episode",
												"episodes",
											)}
										</p>
									) : null}
								</div>
							</Link>
						</li>
					);
				})}
			</ol>
		</section>
	);
}

function MonthChart({
	months,
	busiest,
}: {
	months: number[];
	busiest: number | null;
}) {
	const top = Math.max(...months, 0);
	if (top <= 0) return null;
	return (
		<section
			aria-label="Hours by month"
			className={`${cardClass} flex flex-col h-full`}
		>
			<SectionTitle icon={CalendarDays}>Hours by month</SectionTitle>
			<div
				className="flex-1 flex items-end gap-2"
				style={{ minHeight: 220 }}
			>
				{months.map((hours, index) => {
					const peak = busiest === index + 1;
					return (
						<div
							key={MONTHS[index]}
							className="flex-1 min-w-0 flex flex-col items-center gap-2 h-full"
							title={`${MONTH_NAMES[index]}, ${formatHours(hours)}`}
						>
							<div className="flex-1 w-full flex flex-col items-center justify-end gap-1">
								<span
									className={`text-xs tabular-nums ${
										peak
											? "font-semibold text-foreground"
											: "text-muted-foreground"
									}`}
								>
									{hours > 0 ? hours : ""}
								</span>
								<div
									className={`w-full rounded-md ${
										peak ? "bg-primary" : "bg-primary/30"
									}`}
									style={{
										height: `calc(${Math.max((hours / top) * 100, hours > 0 ? 3 : 0)}% - 20px)`,
										maxWidth: 72,
									}}
									aria-hidden
								/>
							</div>
							<span
								className={`text-xs ${
									peak
										? "font-semibold text-foreground"
										: "text-muted-foreground"
								}`}
							>
								{MONTHS[index]}
							</span>
						</div>
					);
				})}
			</div>
		</section>
	);
}

const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const WEEKDAY_NAMES = [
	"Monday",
	"Tuesday",
	"Wednesday",
	"Thursday",
	"Friday",
	"Saturday",
	"Sunday",
];

// "6 AM" or "11 PM" for an hour of the day.
function hourName(hour: number): string {
	const shown = hour % 12 === 0 ? 12 : hour % 12;
	return `${shown} ${hour < 12 ? "AM" : "PM"}`;
}

type TimeView = "hour" | "weekday";

// Video hours by the hour of day or by weekday that sessions started at, with the peak highlighted.
function TimeOfDay({
	byHour,
	byWeekday,
}: {
	byHour: number[];
	byWeekday: number[];
}) {
	const [view, setView] = useState<TimeView>("hour");
	const values = view === "hour" ? byHour : byWeekday;
	const top = Math.max(...values, 0);
	const peak = top > 0 ? values.indexOf(top) : -1;
	const nameOf = (index: number) =>
		view === "hour" ? hourName(index) : WEEKDAY_NAMES[index];
	return (
		<section
			aria-label="Time of day"
			className={`${cardClass} flex flex-col h-full`}
		>
			<div className="flex flex-wrap items-start justify-between gap-3">
				<SectionTitle icon={Clock}>Time of day</SectionTitle>
				<div
					className="inline-flex rounded-lg border border-border p-1 gap-1"
					role="group"
					aria-label="Group the hours"
				>
					{(
						[
							["hour", "By hour"],
							["weekday", "By day"],
						] as const
					).map(([value, label]) => (
						<button
							key={value}
							type="button"
							onClick={() => setView(value)}
							aria-pressed={view === value}
							className={`watch-focus px-3 py-1 rounded-md text-sm transition-colors ${
								view === value
									? "bg-primary text-primary-foreground"
									: "text-muted-foreground hover:text-foreground"
							}`}
						>
							{label}
						</button>
					))}
				</div>
			</div>
			{peak >= 0 && (
				<p className="mb-4 text-sm text-muted-foreground">
					{view === "hour"
						? `Most watched around ${hourName(peak)}`
						: `Most watched on ${WEEKDAY_NAMES[peak]}s`}
				</p>
			)}
			<div
				className="flex-1 flex items-end"
				style={{ minHeight: 180, gap: view === "hour" ? 3 : 8 }}
			>
				{values.map((hours, index) => {
					const isPeak = index === peak;
					const label =
						view === "hour"
							? index % 6 === 0
								? hourName(index)
								: ""
							: WEEKDAYS[index];
					return (
						<div
							key={`${view}-${index}`}
							className="flex-1 min-w-0 flex flex-col items-center gap-2 h-full"
							title={`${nameOf(index)}, ${formatHours(hours)}`}
						>
							<div className="flex-1 w-full flex flex-col items-center justify-end">
								<div
									className={`w-full rounded-md ${
										isPeak ? "bg-primary" : "bg-primary/30"
									}`}
									style={{
										height: `${top > 0 ? Math.max((hours / top) * 100, hours > 0 ? 3 : 0) : 0}%`,
										maxWidth: 48,
									}}
									aria-hidden
								/>
							</div>
							<span
								className={`text-xs whitespace-nowrap ${
									isPeak
										? "font-semibold text-foreground"
										: "text-muted-foreground"
								}`}
								style={{ height: 16 }}
							>
								{label}
							</span>
						</div>
					);
				})}
			</div>
		</section>
	);
}

function Genres({ genres }: { genres: Review["topGenres"] }) {
	if (genres.length === 0) return null;
	return (
		<section aria-label="Top genres" className={`${cardClass} h-full`}>
			<SectionTitle icon={Tags}>Top genres</SectionTitle>
			<ol className="space-y-4">
				{genres.map((genre, index) => (
					<li key={genre.name} className="space-y-2">
						<p className="flex items-center gap-3">
							<span className="text-muted-foreground font-semibold tabular-nums">
								{index + 1}
							</span>
							<span className="font-medium truncate">
								{genre.name}
							</span>
							<span className="ml-auto text-sm text-muted-foreground tabular-nums">
								{" "}
								{formatHours(genre.hours)}
							</span>
						</p>
						<div className="w-full h-2 bg-muted rounded-full overflow-hidden">
							<div
								className="h-full rounded-full bg-primary"
								style={{
									width: `${Math.round(genre.share * 100)}%`,
								}}
							/>
						</div>
					</li>
				))}
			</ol>
		</section>
	);
}

function Songs({ songs }: { songs: Review["topSongs"] }) {
	if (songs.length === 0) return null;
	return (
		<section aria-label="Top songs" className={`${cardClass} h-full`}>
			<SectionTitle icon={Music2}>Top songs</SectionTitle>
			<ol
				className="grid gap-3"
				style={{
					gridTemplateColumns:
						"repeat(auto-fill, minmax(min(100%, 260px), 1fr))",
				}}
			>
				{songs.map((song, index) => (
					<li key={song.id} className="flex items-center gap-3">
						<span
							className="text-muted-foreground font-semibold tabular-nums text-center"
							style={{ width: 20 }}
						>
							{index + 1}
						</span>
						<div
							className="relative flex-shrink-0 overflow-hidden rounded-lg bg-muted"
							style={{ width: 48, height: 48 }}
						>
							{song.coverUrl ? (
								// eslint-disable-next-line @next/next/no-img-element -- album cover from the music provider
								<img
									src={song.coverUrl}
									alt=""
									loading="lazy"
									className="absolute inset-0 w-full h-full object-cover"
								/>
							) : (
								<div className="absolute inset-0 flex items-center justify-center text-muted-foreground">
									<Music2 className="w-5 h-5" />
								</div>
							)}
						</div>
						<div className="min-w-0">
							<p className="font-medium truncate">{song.title}</p>
							<p className="text-sm text-muted-foreground truncate">
								{[
									song.artist,
									plural(song.plays, "play", "plays"),
								]
									.filter(Boolean)
									.join(", ")}
							</p>
						</div>
					</li>
				))}
			</ol>
		</section>
	);
}

function Artists({ artists }: { artists: Review["topArtists"] }) {
	if (artists.length === 0) return null;
	const top = Math.max(...artists.map((artist) => artist.plays), 1);
	return (
		<section aria-label="Top artists" className={`${cardClass} h-full`}>
			<SectionTitle icon={Mic2}>Top artists</SectionTitle>
			<ol className="space-y-4">
				{artists.map((artist, index) => (
					<li key={artist.name} className="space-y-2">
						<p className="flex items-center gap-3">
							<span className="text-muted-foreground font-semibold tabular-nums">
								{index + 1}
							</span>
							<span className="font-medium truncate">
								{artist.name}
							</span>
							<span className="ml-auto text-sm text-muted-foreground tabular-nums">
								{" "}
								{plural(artist.plays, "play", "plays")}
							</span>
						</p>
						<div className="w-full h-2 bg-muted rounded-full overflow-hidden">
							<div
								className="h-full rounded-full bg-primary"
								style={{
									width: `${Math.round((artist.plays / top) * 100)}%`,
								}}
							/>
						</div>
					</li>
				))}
			</ol>
		</section>
	);
}

// The posters of the year's top titles, fanned out on the right of the hero.
function PosterFan({ review }: { review: Review }) {
	const posters = [...review.topShows, ...review.topMovies]
		.sort((a, b) => b.hours - a.hours)
		.map((title) => watchImageUrl(title.posterPath, "w342"))
		.filter((url): url is string => Boolean(url))
		.slice(0, 3);
	if (posters.length === 0) return null;
	const turns = [-8, 0, 8];
	return (
		<div
			className="relative hidden md:flex items-center justify-center flex-shrink-0"
			style={{ width: "clamp(220px, 22vw, 420px)", height: 300 }}
			aria-hidden
		>
			{posters.map((url, index) => {
				const turn = posters.length === 1 ? 0 : turns[index];
				return (
					<div
						key={url}
						className="absolute overflow-hidden rounded-xl bg-muted shadow-2xl border border-border"
						style={{
							width: "clamp(120px, 9vw, 180px)",
							aspectRatio: "2 / 3",
							transform: `translateX(${turn * 9}px) rotate(${turn}deg)`,
							zIndex: index === 1 ? 2 : 1,
						}}
					>
						{/* eslint-disable-next-line @next/next/no-img-element -- poster from TMDB */}
						<img
							src={url}
							alt=""
							className="absolute inset-0 w-full h-full object-cover"
						/>
					</div>
				);
			})}
		</div>
	);
}

// The banner at the top of a summary, with the year, whose it is, the headline totals and
// the controls passed in.
function ReviewHero({
	review,
	heading,
	subtitle,
	controls,
}: {
	review: Review | null;
	heading: ReactNode;
	subtitle?: ReactNode;
	controls?: ReactNode;
}) {
	const year = review?.year;
	return (
		<section
			aria-label="Summary"
			className="relative overflow-hidden rounded-2xl border border-border mb-8"
			style={{
				background:
					"radial-gradient(circle at 12% 18%, color-mix(in srgb, var(--color-primary) 32%, transparent) 0%, transparent 55%), radial-gradient(circle at 88% 90%, color-mix(in srgb, var(--color-primary) 14%, transparent) 0%, transparent 50%), var(--color-card)",
			}}
		>
			<div
				className="relative flex flex-wrap items-center gap-8"
				style={{ padding: "clamp(24px, 3vw, 48px)" }}
			>
				<div className="flex-1 min-w-0 space-y-4">
					<div className="text-primary font-semibold inline-flex items-center gap-2">
						<Sparkles className="w-5 h-5" />
						{heading}
					</div>
					{year !== undefined && (
						<p
							className="font-bold tabular-nums"
							style={{
								fontSize: "clamp(4rem, 9vw, 9rem)",
								lineHeight: 0.9,
							}}
						>
							{year}
						</p>
					)}
					{subtitle && (
						<div className="text-lg text-muted-foreground">
							{subtitle}
						</div>
					)}
					{review && !review.empty && (
						<p
							className="font-semibold"
							style={{ fontSize: "clamp(1.25rem, 2vw, 2rem)" }}
						>
							{formatHours(review.hoursWatched)} watched
							{review.hoursListened > 0 && (
								<span className="text-muted-foreground font-normal">
									{" "}
									and {formatHours(review.hoursListened)}{" "}
									listened
								</span>
							)}
						</p>
					)}
					{controls}
				</div>
				{review && !review.empty && <PosterFan review={review} />}
			</div>
		</section>
	);
}

export function ReviewBody({ review }: { review: Review }) {
	if (review.empty) {
		return (
			<WatchEmptyState
				icon={Clapperboard}
				title={
					review.final
						? `Nothing played in ${review.year}`
						: `Nothing played in ${review.year} yet`
				}
				text={`Nothing was played in ${review.year} on this profile.`}
				actions={[BROWSE, SEARCH]}
			/>
		);
	}
	const titleCount = review.topShows.length + review.topMovies.length;
	// A month counts as the busiest only when something was watched in it.
	const busiestHours = review.busiestMonth
		? (review.months[review.busiestMonth - 1] ?? 0)
		: 0;
	const music = review.topSongs.length > 0 || review.topArtists.length > 0;
	const timeOfDay =
		(review.hoursByHour ?? []).some((hours) => hours > 0) &&
		(review.hoursByWeekday ?? []).length === 7;
	return (
		<div className="space-y-8">
			<div
				className="grid gap-4"
				style={{
					gridTemplateColumns:
						"repeat(auto-fit, minmax(min(100%, 150px), 1fr))",
				}}
			>
				<Stat
					icon={Clock}
					label="Watched"
					value={formatHours(review.hoursWatched)}
				/>
				<Stat
					icon={Headphones}
					label="Listened"
					value={formatHours(review.hoursListened)}
				/>
				<Stat
					icon={Film}
					label="Movies finished"
					value={String(review.moviesFinished)}
				/>
				<Stat
					icon={Tv}
					label="Episodes finished"
					value={String(review.episodesFinished)}
				/>
				<Stat
					icon={Music2}
					label="Songs played"
					value={String(review.songsPlayed)}
				/>
				{busiestHours > 0 && review.busiestMonth && (
					<Stat
						icon={CalendarDays}
						label="Busiest month"
						value={MONTH_NAMES[review.busiestMonth - 1]}
					/>
				)}
			</div>
			{titleCount < FEW_TITLES && !review.final && (
				<WatchEmptyState
					compact
					icon={Sparkles}
					title="The year is just getting started"
					text="More of the year shows here as this profile watches and listens."
					actions={[BROWSE]}
				/>
			)}
			{[
				{ label: "Top shows", icon: Tv, titles: review.topShows },
				{ label: "Top movies", icon: Film, titles: review.topMovies },
			].map((list) => (
				<TitleList
					key={list.label}
					label={list.label}
					icon={list.icon}
					titles={list.titles}
				/>
			))}
			<div className="flex flex-wrap gap-6">
				{review.topGenres.length > 0 && (
					<div className="min-w-0" style={{ flex: "1 1 340px" }}>
						<Genres genres={review.topGenres} />
					</div>
				)}
				{Math.max(...review.months, 0) > 0 && (
					<div className="min-w-0" style={{ flex: "1.7 1 520px" }}>
						<MonthChart
							months={review.months}
							busiest={review.busiestMonth}
						/>
					</div>
				)}
				{timeOfDay && (
					<div className="min-w-0" style={{ flex: "1 1 340px" }}>
						<TimeOfDay
							byHour={review.hoursByHour ?? []}
							byWeekday={review.hoursByWeekday ?? []}
						/>
					</div>
				)}
			</div>
			{music && (
				<div className="flex flex-wrap gap-6">
					{review.topSongs.length > 0 && (
						<div className="min-w-0" style={{ flex: "2 1 560px" }}>
							<Songs songs={review.topSongs} />
						</div>
					)}
					{review.topArtists.length > 0 && (
						<div className="min-w-0" style={{ flex: "1 1 340px" }}>
							<Artists artists={review.topArtists} />
						</div>
					)}
				</div>
			)}
		</div>
	);
}

function ShareControls({
	review,
	queryKey,
}: {
	review: Review;
	queryKey: unknown[];
}) {
	const queryClient = useQueryClient();
	const [copied, setCopied] = useState(false);
	const share = useMutation({
		meta: { inlineError: true },
		mutationFn: (shared: boolean) => shareYearReview(review.year, shared),
		onSuccess: (next) =>
			queryClient.setQueryData(queryKey, (current?: Review) =>
				current ? { ...current, shared: next.shared } : current,
			),
	});
	const link =
		typeof window === "undefined"
			? sharedReviewPath(review.profileId, review.year)
			: `${window.location.origin}${sharedReviewPath(review.profileId, review.year)}`;
	return (
		<div className="space-y-2">
			<div className="flex flex-wrap items-center gap-3">
				<button
					type="button"
					role="switch"
					aria-checked={review.shared}
					onClick={() => share.mutate(!review.shared)}
					disabled={share.isPending}
					className="watch-focus inline-flex items-center gap-3 px-3 py-2 cursor-pointer rounded-lg bg-muted hover:bg-accent transition disabled:opacity-50"
				>
					<span
						className={`relative inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-colors ${
							review.shared ? "bg-primary" : "bg-background"
						}`}
					>
						<span
							className={`inline-block h-4 w-4 transform rounded-full bg-white transition-transform ${
								review.shared
									? "translate-x-6"
									: "translate-x-1"
							}`}
						/>
					</span>
					<Share2 className="w-4 h-4" />
					Share with other users of this server
				</button>
				{review.shared && (
					<button
						type="button"
						onClick={() => {
							void navigator.clipboard
								?.writeText(link)
								.then(() => setCopied(true))
								.catch(() => setCopied(false));
						}}
						className={watchSmallButton}
					>
						{copied ? (
							<Check className="w-4 h-4" />
						) : (
							<Copy className="w-4 h-4" />
						)}
						{copied ? "Link copied" : "Copy link"}
					</button>
				)}
			</div>
			{!review.shared && (
				<p className="text-sm text-muted-foreground inline-flex items-center gap-2">
					<Lock className="w-4 h-4" />
					Only this profile can see its year in review until it is
					shared.
				</p>
			)}
			{share.isError && (
				<p className="text-sm text-destructive" role="alert">
					{apiErrorMessage(share.error, "Sharing did not change.")}
				</p>
			)}
		</div>
	);
}

export default function YearReview() {
	const [year, setYear] = useState<number | null>(null);
	const queryKey = [DISCOVERY_QUERY_KEY, "review", year ?? "current"];
	const { data, isPending, isError } = useQuery({
		queryKey,
		queryFn: () => getYearReview(year ?? undefined),
		staleTime: 60_000,
	});
	const shown = data?.year ?? year;

	return (
		<div style={{ padding: WATCH_PAGE_PADDING }}>
			<ReviewHero
				review={data ?? null}
				heading={<h1>Year in review</h1>}
				subtitle={
					data?.profileName ? (
						<p>
							{data.profileName}, {data.year}
							{data.final ? "" : ", so far"}
						</p>
					) : undefined
				}
				controls={
					data ? (
						<div className="flex flex-wrap items-start gap-3 pt-2">
							{data.years && data.years.length > 0 && (
								<div style={{ width: 140 }}>
									<SelectDropdown<number>
										value={shown ?? data.year}
										options={data.years.map((value) => ({
											value,
											label: String(value),
										}))}
										onChange={(value) => setYear(value)}
										className={watchDropdownClass}
										ariaLabel="Year"
									/>
								</div>
							)}
							<ShareControls review={data} queryKey={queryKey} />
						</div>
					) : undefined
				}
			/>
			{isPending ? (
				<WatchPageMessage>
					<Loader2 className="w-10 h-10 animate-spin text-muted-foreground" />
				</WatchPageMessage>
			) : isError || !data ? (
				<WatchPageMessage>
					<p className="text-lg text-destructive">
						The year in review could not be loaded.
					</p>
				</WatchPageMessage>
			) : (
				<ReviewBody review={data} />
			)}
		</div>
	);
}

export function SharedYearReview({
	profileId,
	year,
}: {
	profileId: number;
	year: number;
}) {
	const { data, isPending, isError } = useQuery({
		queryKey: [DISCOVERY_QUERY_KEY, "shared-review", profileId, year],
		queryFn: () => getSharedReview(profileId, year),
		staleTime: 60_000,
	});
	return (
		<div style={{ padding: WATCH_PAGE_PADDING }}>
			{isPending ? (
				<WatchPageMessage>
					<Loader2 className="w-10 h-10 animate-spin text-muted-foreground" />
				</WatchPageMessage>
			) : isError || !data ? (
				<WatchEmptyState
					icon={Lock}
					title="Year in review unavailable"
					text="This year in review is private or does not exist."
					actions={[BROWSE]}
				/>
			) : (
				<>
					<ReviewHero
						review={data}
						heading={
							<h1>
								{data.profileName
									? `${data.profileName}, ${data.year}`
									: `Year in review ${data.year}`}
							</h1>
						}
					/>
					<ReviewBody review={data} />
				</>
			)}
		</div>
	);
}
