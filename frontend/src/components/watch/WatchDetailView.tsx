"use client";

import dynamic from "next/dynamic";
import { useEffect, useState, type ReactNode } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
	Bookmark,
	Check,
	Clapperboard,
	Eye,
	Film,
	Loader2,
	Play,
	RotateCcw,
	Shuffle,
	Star,
	User,
} from "lucide-react";
import SelectDropdown from "@/components/SelectDropdown";
import { MusicItemMenu } from "@/components/music/MusicActions";
import { playHref } from "@/components/player/PlayButtons";
import {
	useMusicPlayer,
	type MusicTrack,
} from "@/components/player/MusicPlayerContext";
import {
	getShowPreferences,
	saveShowPreferences,
	setWatched,
	SHOW_PREFERENCES_QUERY_KEY,
	type PlaybackMediaType,
	type ShowPreferences,
	type ShowPreferencesUpdate,
} from "@/lib/api/playback";
import { languageName } from "@/lib/playback/labels";
import { canResume } from "@/lib/playback/resume";
import { formatTimecode } from "@/lib/playback/time";
import {
	getTitleMoments,
	getWatchDetail,
	progressPercent,
	WATCH_QUERY_KEY,
	watchImageUrl,
	type DetailMediaType,
	type WatchDetail,
	type WatchEpisode,
	type WatchTrack,
} from "@/lib/api/watch";
import { refreshWatchState } from "@/lib/api/watchState";
import LaterToggle from "./LaterToggle";
import { ArrivingBanner } from "./ArrivingSoon";
import { ListeningPanel } from "@/components/music/ItemListening";
import { SoundtrackFor, SoundtrackRow } from "@/components/music/Soundtracks";
import { ProgressLine } from "./WatchCard";
import { FrameLayer, WATCHED_IMAGE_STYLE } from "./MomentImage";
import ScrollRow from "./ScrollRow";
import { SPOILER_IMAGE_STYLE, useSpoilerFree } from "./spoilers";
import DiscoveryDetailExtras, {
	MoreLikeThis,
	PersonLink,
} from "./DiscoveryDetailExtras";
import DetailExtras from "./DetailExtras";
import { DetailMoreMenu, EpisodeMoreMenu, SeasonMoreMenu } from "./DetailMenus";
import { useVersionChoice, VersionDropdown } from "./VersionPicker";
import { useShufflePlay } from "./WatchRow";

// The trailer opens on request, so its code loads then.
const TrailerModal = dynamic(() => import("./TrailerModal"), { ssr: false });

const primaryButton =
	"watch-focus inline-flex items-center gap-2 px-6 py-3 rounded-lg bg-primary text-primary-foreground font-semibold hover:opacity-90 transition cursor-pointer disabled:opacity-50";
const secondaryButton =
	"watch-focus inline-flex items-center gap-2 px-5 py-3 rounded-lg bg-white/10 text-white font-semibold hover:bg-white/20 transition cursor-pointer disabled:opacity-50 backdrop-blur-sm";
// The More button, square and as tall as the buttons beside it.
const moreButton =
	"watch-focus inline-flex items-center justify-center w-12 h-12 shrink-0 rounded-lg bg-white/10 text-white hover:bg-white/20 transition cursor-pointer backdrop-blur-sm";
// The version dropdown, as tall as the buttons beside it, with long labels cut short.
const versionButton =
	"watch-focus inline-flex items-center justify-between gap-2 h-12 px-4 max-w-xs rounded-lg bg-white/10 text-white font-semibold hover:bg-white/20 transition cursor-pointer disabled:opacity-50 backdrop-blur-sm";
// Keywords shown before the chip that shows the rest.
const KEYWORDS_SHOWN = 8;

// "1h 52m" or "48m" from minutes.
export function formatRuntime(minutes: number | null): string | null {
	if (!minutes || minutes <= 0) return null;
	const hours = Math.floor(minutes / 60);
	const rest = Math.round(minutes % 60);
	if (hours === 0) return `${rest}m`;
	return rest ? `${hours}h ${rest}m` : `${hours}h`;
}

// Marks an item watched or unwatched and reloads Watch mode and the progress queries.
function useMarkWatched() {
	const queryClient = useQueryClient();
	return useMutation({
		mutationFn: ({
			mediaType,
			id,
			watched,
		}: {
			mediaType: PlaybackMediaType;
			id: number;
			watched: boolean;
		}) => setWatched(mediaType, id, watched),
		onSuccess: () => {
			refreshWatchState(queryClient);
		},
	});
}

function albumQueue(detail: WatchDetail): MusicTrack[] {
	const artwork = watchImageUrl(detail.posterPath, "w500");
	return detail.tracks
		.filter((track) => track.playable)
		.map((track) => ({
			id: track.id,
			title: track.title,
			artist: track.artist ?? detail.artist,
			album: detail.title,
			artworkUrl: artwork,
			duration: track.duration,
			albumId: detail.id,
		}));
}

function shuffled<T>(items: T[]): T[] {
	const copy = [...items];
	for (let index = copy.length - 1; index > 0; index--) {
		const swap = Math.floor(Math.random() * (index + 1));
		[copy[index], copy[swap]] = [copy[swap], copy[index]];
	}
	return copy;
}

// Seconds left to play from where the profile would start, for the Ends at time.
function remainingSeconds(detail: WatchDetail): number | null {
	const total =
		detail.duration ?? (detail.runtime ? detail.runtime * 60 : null);
	if (!total) return null;
	const from =
		detail.mediaType === "movie"
			? canResume(detail.progress)
				? detail.progress.position
				: 0
			: (detail.next?.resumePosition ?? 0);
	return Math.max(total - from, 0);
}

// The wall clock, read again every half minute so the Ends at time stays current.
function useClock(): number | null {
	const [now, setNow] = useState<number | null>(null);
	useEffect(() => {
		const tick = () => setNow(Date.now());
		tick();
		const timer = window.setInterval(tick, 30_000);
		return () => window.clearInterval(timer);
	}, []);
	return now;
}

function EndsAt({ detail }: { detail: WatchDetail }) {
	const now = useClock();
	const left = remainingSeconds(detail);
	if (now === null || left === null || !detail.playable) return null;
	if (detail.mediaType !== "movie" && !detail.next && !detail.again)
		return null;
	const end = new Date(now + left * 1000).toLocaleTimeString([], {
		hour: "numeric",
		minute: "2-digit",
	});
	return <span>Ends at {end}</span>;
}

function ShuffleSeries({ detail }: { detail: WatchDetail }) {
	const shuffle = useShufflePlay();
	return (
		<span className="inline-flex flex-col gap-1">
			<button
				type="button"
				onClick={() =>
					shuffle.run(
						detail.mediaType as "show" | "anime",
						String(detail.id),
					)
				}
				disabled={shuffle.busy}
				className={secondaryButton}
				aria-label={`Shuffle ${detail.title}`}
			>
				{shuffle.busy ? (
					<Loader2 className="w-5 h-5 animate-spin" />
				) : (
					<Shuffle className="w-5 h-5" />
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

// The hero's buttons in their order: play, play from start, shuffle, trailer, watched, Up Later,
// then the More menu. A version choice, when a title has several, sits before the More menu.
function PlayActions({ detail }: { detail: WatchDetail }) {
	const markWatched = useMarkWatched();
	const musicPlayer = useMusicPlayer();
	const [trailerOpen, setTrailerOpen] = useState(false);
	const series = detail.mediaType === "show" || detail.mediaType === "anime";
	// The movie version Play and Resume start, when the movie has several.
	const version = useVersionChoice(
		"movie",
		detail.id,
		detail.mediaType === "movie" && detail.playable
			? detail.versions
			: undefined,
	);

	const buttons: ReactNode[] = [];
	if (detail.mediaType === "movie" && detail.playable) {
		const resumable = canResume(detail.progress);
		buttons.push(
			<Link
				key="play"
				href={playHref("movie", detail.id, undefined, version.fileId)}
				className={primaryButton}
				data-spatial-default
			>
				<Play className="w-5 h-5" />
				{resumable
					? `Resume from ${formatTimecode(detail.progress!.position)}`
					: "Play"}
			</Link>,
		);
		if (resumable)
			buttons.push(
				<Link
					key="restart"
					href={playHref("movie", detail.id, 0, version.fileId)}
					className={secondaryButton}
				>
					<RotateCcw className="w-5 h-5" />
					Play from start
				</Link>,
			);
	}
	if (series && detail.next) {
		const next = detail.next;
		buttons.push(
			<Link
				key="play"
				href={playHref(next.mediaType, next.id)}
				className={primaryButton}
				data-spatial-default
			>
				<Play className="w-5 h-5" />
				<span className="truncate" style={{ maxWidth: "60vw" }}>
					{next.resumePosition > 0
						? `Resume ${next.title}`
						: `Play ${next.title}`}
				</span>
			</Link>,
		);
		if (next.resumePosition > 0)
			buttons.push(
				<Link
					key="restart"
					href={playHref(next.mediaType, next.id, 0)}
					className={secondaryButton}
				>
					<RotateCcw className="w-5 h-5" />
					Play from start
				</Link>,
			);
	}
	if (series && !detail.next && detail.again)
		buttons.push(
			<Link
				key="play"
				href={playHref(detail.again.mediaType, detail.again.id, 0)}
				className={primaryButton}
				data-spatial-default
				title={detail.again.title}
			>
				<RotateCcw className="w-5 h-5" />
				Play again
			</Link>,
		);
	if (series && detail.playable)
		buttons.push(<ShuffleSeries key="shuffle" detail={detail} />);
	if (detail.mediaType === "album") {
		const queue = albumQueue(detail);
		if (queue.length > 0) {
			buttons.push(
				<button
					key="play"
					type="button"
					onClick={() => musicPlayer.playQueue(queue, 0)}
					className={primaryButton}
					data-spatial-default
				>
					<Play className="w-5 h-5" />
					Play album
				</button>,
				<button
					key="shuffle"
					type="button"
					onClick={() => musicPlayer.playQueue(shuffled(queue), 0)}
					className={secondaryButton}
				>
					<Shuffle className="w-5 h-5" />
					Shuffle
				</button>,
			);
		}
	}
	// A trailer in the title's own folder plays in the player before the online one.
	if (detail.trailerExtraId) {
		buttons.push(
			<Link
				key="trailer"
				href={playHref("extra", detail.trailerExtraId)}
				className={secondaryButton}
			>
				<Film className="w-5 h-5" />
				Trailer
			</Link>,
		);
	} else if (detail.trailerKey) {
		buttons.push(
			<button
				key="trailer"
				type="button"
				onClick={() => setTrailerOpen(true)}
				className={secondaryButton}
			>
				<Film className="w-5 h-5" />
				Trailer
			</button>,
		);
	}
	if (detail.mediaType === "movie") {
		const watched = detail.progress?.watched === true;
		buttons.push(
			<button
				key="watched"
				type="button"
				onClick={() =>
					markWatched.mutate({
						mediaType: "movie",
						id: detail.id,
						watched: !watched,
					})
				}
				disabled={markWatched.isPending}
				className={secondaryButton}
				aria-pressed={watched}
				title={watched ? "Mark as unwatched" : undefined}
			>
				{watched ? (
					<WatchedMark size="md" />
				) : (
					<Eye className="w-5 h-5" />
				)}
				{watched ? "Watched" : "Mark watched"}
			</button>,
		);
	}
	buttons.push(
		<LaterToggle
			key="later"
			item={{
				mediaType: detail.mediaType,
				id: detail.id,
				title: detail.title,
			}}
		/>,
	);
	if (version.versions.length > 1)
		buttons.push(
			<VersionDropdown
				key="version"
				choice={version}
				className={versionButton}
			/>,
		);
	if (detail.mediaType === "album")
		buttons.push(
			<MusicItemMenu
				key="more"
				item={{ kind: "album", id: detail.id, title: detail.title }}
				canPlay={detail.tracks.some((track) => track.playable)}
				buttonClassName={moreButton}
				iconClassName="w-5 h-5"
			/>,
		);
	else
		buttons.push(
			<DetailMoreMenu
				key="more"
				detail={detail}
				buttonClassName={moreButton}
			/>,
		);

	return (
		<>
			<div
				className="flex flex-wrap items-start gap-3"
				style={
					// The buttons may run past the text column to keep More and the version
					// dropdown on the first line, up to the page gutter. Album covers sit
					// beside the column, so album buttons stay inside it.
					detail.mediaType === "album"
						? undefined
						: {
								width: "max-content",
								maxWidth:
									"calc(100vw - 2 * var(--watch-gutter))",
							}
				}
			>
				{buttons}
			</div>
			{trailerOpen && detail.trailerKey && (
				<TrailerModal
					trailerKey={detail.trailerKey}
					title={detail.title}
					onClose={() => setTrailerOpen(false)}
				/>
			)}
		</>
	);
}

type AutoplayChoice = "profile" | "on" | "off";

function rememberedSubtitle(preferences: ShowPreferences): string | null {
	const subtitle = preferences.subtitle;
	if (!subtitle) return null;
	if (!subtitle.enabled) return "Subtitles off";
	const flags = [
		subtitle.forced ? "forced" : null,
		subtitle.hearingImpaired ? "SDH" : null,
	].filter(Boolean);
	const language =
		languageName(subtitle.language) ?? subtitle.language ?? "Unknown";
	return `Subtitles ${language}${flags.length ? ` (${flags.join(", ")})` : ""}`;
}

// Autoplay for this show and the audio and subtitle choices the player remembered for it.
function ShowPlaybackChoices({ detail }: { detail: WatchDetail }) {
	const kind = detail.mediaType === "anime" ? "anime" : "show";
	const queryClient = useQueryClient();
	const queryKey = [SHOW_PREFERENCES_QUERY_KEY, kind, detail.id];
	const { data: preferences } = useQuery({
		queryKey,
		queryFn: () => getShowPreferences(kind, detail.id),
		staleTime: 30_000,
	});
	const save = useMutation({
		mutationFn: (update: ShowPreferencesUpdate) =>
			saveShowPreferences(kind, detail.id, update),
		onSuccess: (stored) => queryClient.setQueryData(queryKey, stored),
	});
	if (!preferences) return null;

	const choice: AutoplayChoice =
		preferences.autoplayNext === null
			? "profile"
			: preferences.autoplayNext
				? "on"
				: "off";
	const remembered = [
		preferences.audioLanguage
			? `Audio ${languageName(preferences.audioLanguage) ?? preferences.audioLanguage}`
			: null,
		rememberedSubtitle(preferences),
	].filter((part): part is string => part !== null);

	return (
		<div className="flex flex-wrap items-center gap-3 mt-4 text-white/85">
			<span className="text-sm font-medium">Autoplay next episode</span>
			<SelectDropdown<AutoplayChoice>
				value={choice}
				options={[
					{
						value: "profile",
						label: `Profile setting (${preferences.profileAutoplayNext ? "on" : "off"})`,
					},
					{ value: "on", label: "On for this show" },
					{ value: "off", label: "Off for this show" },
				]}
				onChange={(value) =>
					save.mutate({
						autoplayNext:
							value === "profile" ? null : value === "on",
					})
				}
				disabled={save.isPending}
				ariaLabel="Autoplay next episode for this show"
				className="watch-focus flex items-center justify-between gap-2 px-3 py-2 rounded-lg bg-white/10 text-white hover:bg-white/20 transition text-sm cursor-pointer"
			/>
			{remembered.length > 0 && (
				<>
					<span className="text-sm text-white/70">
						Remembered: {remembered.join(", ")}
					</span>
					<button
						type="button"
						onClick={() =>
							save.mutate({ audioLanguage: null, subtitle: null })
						}
						disabled={save.isPending}
						className="watch-focus px-3 py-2 rounded-lg bg-white/10 text-white hover:bg-white/20 transition text-sm font-medium cursor-pointer disabled:opacity-50"
					>
						Forget track choices
					</button>
				</>
			)}
		</div>
	);
}

// A filled check in the accent color, the mark every watched title and episode carries.
function WatchedMark({ size }: { size: "sm" | "md" }) {
	const box = size === "sm" ? 18 : 20;
	return (
		<span
			className="inline-flex items-center justify-center rounded-full bg-primary text-primary-foreground shrink-0"
			style={{ width: box, height: box }}
		>
			<Check
				className={size === "sm" ? "w-3 h-3" : "w-3.5 h-3.5"}
				strokeWidth={3}
			/>
		</span>
	);
}

function EpisodeRow({
	episode,
	detail,
}: {
	episode: WatchEpisode;
	detail: WatchDetail;
}) {
	const markWatched = useMarkWatched();
	const still = watchImageUrl(episode.stillPath, "w500");
	const percent = progressPercent(episode.progress);
	const watched = episode.progress?.watched === true;
	// A profile that hides spoilers sees no still or description of an unwatched episode.
	const hideSpoilers = useSpoilerFree() && !watched;
	const label = `Episode ${episode.episodeNumber}, ${episode.title}`;
	const runtime = formatRuntime(episode.runtime);
	const stillStyle = hideSpoilers
		? SPOILER_IMAGE_STYLE
		: watched
			? WATCHED_IMAGE_STYLE
			: undefined;

	const thumbnail = (
		<div
			className="relative overflow-hidden rounded-lg bg-muted flex-shrink-0"
			style={{
				width: "clamp(140px, 22vw, 280px)",
				aspectRatio: "16 / 9",
			}}
		>
			{still && (
				// eslint-disable-next-line @next/next/no-img-element -- episode still from TMDB
				<img
					src={still}
					alt=""
					loading="lazy"
					className="absolute inset-0 w-full h-full object-cover"
					style={stillStyle}
					data-spoiler-hidden={hideSpoilers ? "" : undefined}
				/>
			)}
			{/* Without a TMDB still, a frame of the episode's file stands in for it. */}
			{!still && episode.frameUrl && (
				<FrameLayer
					key={episode.frameUrl}
					src={episode.frameUrl}
					spoiler={hideSpoilers}
					watched={watched}
				/>
			)}
			{episode.playable && (
				<span className="absolute inset-0 flex items-center justify-center">
					<span className="p-2 rounded-full bg-black/60 text-white">
						<Play className="w-5 h-5" />
					</span>
				</span>
			)}
			{watched && (
				<span className="absolute top-2 left-2 inline-flex items-center gap-1.5 pl-1 pr-2.5 py-1 rounded-full bg-black/70 backdrop-blur text-xs font-semibold text-white">
					<WatchedMark size="sm" />
					Watched
				</span>
			)}
			<ProgressLine percent={percent ?? (watched ? 100 : null)} />
		</div>
	);

	return (
		<li className="flex flex-col sm:flex-row gap-4 p-2 rounded-xl">
			{episode.playable ? (
				<Link
					href={playHref(episode.mediaType, episode.id)}
					className="watch-card rounded-lg self-start"
					aria-label={`Play ${label}`}
				>
					{thumbnail}
				</Link>
			) : (
				thumbnail
			)}
			<div className="flex-1 min-w-0">
				<div className="flex items-start gap-3">
					<div className="flex-1 min-w-0">
						<p className="text-lg font-semibold">
							<span className="text-muted-foreground mr-2">
								{episode.episodeNumber}.
							</span>
							{episode.title}
						</p>
						<p className="text-sm text-muted-foreground">
							{[runtime, episode.airDate?.slice(0, 10)]
								.filter(Boolean)
								.join(" · ")}
							{!episode.playable && (runtime || episode.airDate)
								? " · "
								: ""}
							{!episode.playable && "Not in the library yet"}
						</p>
					</div>
					<button
						type="button"
						onClick={() =>
							markWatched.mutate({
								mediaType: episode.mediaType,
								id: episode.id,
								watched: !watched,
							})
						}
						disabled={markWatched.isPending}
						className={`watch-focus shrink-0 inline-flex items-center gap-2 px-3 py-1.5 rounded-full text-sm font-medium transition cursor-pointer disabled:opacity-50 ${
							watched
								? "bg-primary/20 text-primary hover:bg-primary/30"
								: "bg-white/10 text-muted-foreground hover:bg-white/20 hover:text-foreground"
						}`}
						aria-label={`${watched ? "Mark as unwatched" : "Mark as watched"} ${label}`}
						title={
							watched ? "Mark as unwatched" : "Mark as watched"
						}
						aria-pressed={watched}
					>
						{watched ? (
							<WatchedMark size="sm" />
						) : (
							<Eye className="w-4 h-4" />
						)}
						{watched ? "Watched" : "Mark watched"}
					</button>
					<EpisodeMoreMenu episode={episode} detail={detail} />
				</div>
				{episode.overview && !hideSpoilers && (
					<p className="watch-clamp-3 text-foreground/80 mt-1">
						{episode.overview}
					</p>
				)}
				{episode.overview && hideSpoilers && (
					<p className="text-sm text-muted-foreground mt-1">
						The description shows once this episode is watched.
					</p>
				)}
			</div>
		</li>
	);
}

function SeasonsSection({ detail }: { detail: WatchDetail }) {
	const seasons = detail.seasons.filter(
		(season) => season.episodes.length > 0,
	);
	// Opens on the season of the next episode, else the first regular season.
	const nextSeason = seasons.find((season) =>
		season.episodes.some((episode) => episode.id === detail.next?.id),
	);
	const firstRegular = seasons.find((season) => season.seasonNumber > 0);
	const [chosen, setChosen] = useState<number | null>(null);
	const selected =
		chosen ??
		nextSeason?.seasonNumber ??
		firstRegular?.seasonNumber ??
		seasons[0]?.seasonNumber;
	const season = seasons.find((entry) => entry.seasonNumber === selected);
	if (seasons.length === 0) return null;

	const seasonLabel = (number: number, title: string | null) =>
		title || (number === 0 ? "Specials" : `Season ${number}`);

	return (
		<section aria-label="Episodes" className="space-y-4">
			<div className="flex flex-wrap items-center gap-3">
				<h2 className="text-2xl font-semibold">Episodes</h2>
				{seasons.length > 1 && (
					<div style={{ width: 220 }}>
						<SelectDropdown
							value={selected ?? 0}
							options={seasons.map((entry) => ({
								value: entry.seasonNumber,
								label: seasonLabel(
									entry.seasonNumber,
									entry.title,
								),
							}))}
							onChange={(value) => setChosen(value)}
							ariaLabel="Season"
							className="watch-focus w-full flex items-center justify-between gap-2 px-4 py-2.5 rounded-lg bg-muted border border-border text-left cursor-pointer font-medium"
						/>
					</div>
				)}
				{season && (
					<SeasonMoreMenu
						season={season}
						label={seasonLabel(season.seasonNumber, season.title)}
						detail={detail}
					/>
				)}
			</div>
			{season && (
				<ol className="space-y-2">
					{season.episodes.map((episode) => (
						<EpisodeRow
							key={episode.id}
							episode={episode}
							detail={detail}
						/>
					))}
				</ol>
			)}
		</section>
	);
}

function TrackList({ detail }: { detail: WatchDetail }) {
	const musicPlayer = useMusicPlayer();
	const queue = albumQueue(detail);
	if (detail.tracks.length === 0) return null;

	const play = (track: WatchTrack) => {
		const index = queue.findIndex((entry) => entry.id === track.id);
		musicPlayer.playQueue(queue, Math.max(index, 0));
	};

	return (
		<section aria-label="Tracks" className="space-y-3">
			<h2 className="text-2xl font-semibold">Tracks</h2>
			<ol className="space-y-1">
				{detail.tracks.map((track, index) => {
					const current = musicPlayer.current?.id === track.id;
					return (
						<li key={track.id} className="flex items-center gap-2">
							<button
								type="button"
								onClick={() => play(track)}
								disabled={!track.playable}
								className={`watch-focus flex-1 min-w-0 flex items-center gap-4 px-4 py-3 rounded-lg text-left transition cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed ${
									current
										? "bg-primary/20"
										: "hover:bg-accent"
								}`}
								aria-label={`Play ${track.title}`}
							>
								<span className="w-8 text-right text-muted-foreground tabular-nums">
									{track.trackNumber ?? index + 1}
								</span>
								<span className="flex-1 min-w-0">
									<span className="block font-medium truncate">
										{track.title}
										{track.explicit && (
											<span className="ml-2 px-1.5 py-0.5 rounded text-xs font-semibold bg-muted text-muted-foreground">
												E
											</span>
										)}
									</span>
									{track.artist &&
										track.artist !== detail.artist && (
											<span className="block text-sm text-muted-foreground truncate">
												{track.artist}
											</span>
										)}
								</span>
								<span className="text-sm text-muted-foreground tabular-nums">
									{track.duration
										? formatTimecode(track.duration)
										: ""}
								</span>
								<Play className="w-5 h-5 text-primary flex-shrink-0" />
							</button>
							<MusicItemMenu
								item={{
									kind: "track",
									id: track.id,
									title: track.title,
									albumId: detail.id,
								}}
								canPlay={track.playable}
								buttonClassName="watch-focus shrink-0 p-2 rounded-full text-muted-foreground hover:bg-muted hover:text-foreground transition cursor-pointer"
							/>
						</li>
					);
				})}
			</ol>
		</section>
	);
}

function CastRow({ detail }: { detail: WatchDetail }) {
	if (detail.topCast.length === 0) return null;
	return (
		<section aria-label="Cast" className="space-y-3">
			<h2 className="text-2xl font-semibold">Cast</h2>
			<ScrollRow
				label="Cast"
				itemCount={detail.topCast.length}
				className="flex gap-4 overflow-x-auto py-2"
			>
				{detail.topCast.map((person) => {
					const photo = watchImageUrl(person.profilePath, "w185");
					return (
						<PersonLink
							mediaType={detail.mediaType}
							personId={person.id}
							key={`${person.id}-${person.character ?? ""}`}
							className="flex-shrink-0 text-center"
							style={{ width: 120 }}
						>
							<div
								className="mx-auto rounded-full overflow-hidden bg-muted flex items-center justify-center"
								style={{ width: 96, height: 96 }}
							>
								{photo ? (
									// eslint-disable-next-line @next/next/no-img-element -- cast photo from TMDB
									<img
										src={photo}
										alt=""
										loading="lazy"
										className="w-full h-full object-cover"
									/>
								) : (
									<User className="w-10 h-10 text-muted-foreground" />
								)}
							</div>
							<p className="mt-2 text-sm font-medium truncate">
								{person.name}
							</p>
							{person.character && (
								<p className="text-xs text-muted-foreground truncate">
									{person.character}
								</p>
							)}
						</PersonLink>
					);
				})}
			</ScrollRow>
		</section>
	);
}

function Crew({ detail }: { detail: WatchDetail }) {
	const rows: [string, WatchDetail["directors"]][] = [];
	if (detail.directors.length)
		rows.push([
			detail.mediaType === "movie" ? "Directed by" : "Created by",
			detail.directors,
		]);
	if (detail.writers.length) rows.push(["Written by", detail.writers]);
	if (rows.length === 0 && detail.studios.length === 0) return null;
	return (
		<section aria-label="Crew" className="space-y-3">
			<h2 className="text-2xl font-semibold">Crew</h2>
			<dl
				className="grid gap-x-6 gap-y-2 text-foreground/80"
				style={{ gridTemplateColumns: "auto 1fr" }}
			>
				{rows.map(([key, people]) => (
					<div key={key} className="contents">
						<dt className="text-muted-foreground">{key}</dt>
						<dd className="flex flex-wrap gap-x-1">
							{people.map((person, index) => (
								<span key={`${person.id}-${person.name}`}>
									<PersonLink
										mediaType={detail.mediaType}
										personId={person.id}
										className="hover:text-primary transition"
									>
										{person.name}
									</PersonLink>
									{index < people.length - 1 ? "," : ""}
								</span>
							))}
						</dd>
					</div>
				))}
				{detail.studios.length > 0 && (
					<div className="contents">
						<dt className="text-muted-foreground">Studio</dt>
						<dd>{detail.studios.join(", ")}</dd>
					</div>
				)}
			</dl>
		</section>
	);
}

function momentTime(seconds: number): string {
	return formatTimecode(Math.max(0, Math.floor(seconds)));
}

const momentChip =
	"watch-focus inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-muted hover:bg-accent transition font-medium";

// The profile's bookmarks and the account's clips of the title, shown only when there are any.
function TitleMoments({ detail }: { detail: WatchDetail }) {
	const video =
		detail.mediaType === "movie" ||
		detail.mediaType === "show" ||
		detail.mediaType === "anime";
	const { data } = useQuery({
		queryKey: [WATCH_QUERY_KEY, "moments", detail.mediaType, detail.id],
		queryFn: () =>
			getTitleMoments(
				detail.mediaType as "movie" | "show" | "anime",
				detail.id,
			),
		enabled: video && detail.playable,
		staleTime: 60_000,
		retry: false,
	});
	if (!data || (data.bookmarks.length === 0 && data.clips.length === 0))
		return null;
	return (
		<section aria-label="Bookmarks and clips" className="space-y-6">
			{data.bookmarks.length > 0 && (
				<div className="space-y-3">
					<h2 className="text-2xl font-semibold">Bookmarks</h2>
					<div className="flex flex-wrap gap-3">
						{data.bookmarks.map((bookmark) => (
							<Link
								key={bookmark.id}
								href={playHref(
									bookmark.mediaType,
									bookmark.mediaId,
									Math.floor(bookmark.position),
								)}
								className={momentChip}
								style={{ maxWidth: 420 }}
							>
								<Bookmark className="w-4 h-4 text-primary shrink-0" />
								<span className="tabular-nums shrink-0">
									{bookmark.episodeCode
										? `${bookmark.episodeCode} `
										: ""}
									{momentTime(bookmark.position)}
								</span>
								{bookmark.note && (
									<span className="truncate text-muted-foreground font-normal">
										{bookmark.note}
									</span>
								)}
							</Link>
						))}
					</div>
				</div>
			)}
			{data.clips.length > 0 && (
				<div className="space-y-3">
					<h2 className="text-2xl font-semibold">Clips</h2>
					<div className="flex flex-wrap gap-3">
						{data.clips.map((clip) => (
							<Link
								key={clip.id}
								href="/watch/clips"
								className={momentChip}
								style={{ maxWidth: 420 }}
							>
								<Clapperboard className="w-4 h-4 text-primary shrink-0" />
								<span className="truncate">
									{clip.title ||
										`${clip.episodeCode ? `${clip.episodeCode} ` : ""}${momentTime(clip.start)}`}
								</span>
								<span className="text-muted-foreground font-normal tabular-nums shrink-0">
									{momentTime(clip.duration)}
								</span>
								{!clip.mine && clip.owner && (
									<span className="text-muted-foreground font-normal truncate">
										from {clip.owner}
									</span>
								)}
							</Link>
						))}
					</div>
				</div>
			)}
		</section>
	);
}

// The keyword chips, the first few and a chip that shows the rest. Each opens the browse page
// filtered to that keyword.
function KeywordChips({ detail }: { detail: WatchDetail }) {
	const [all, setAll] = useState(false);
	if (detail.keywords.length === 0) return null;
	const shown = all
		? detail.keywords
		: detail.keywords.slice(0, KEYWORDS_SHOWN);
	const hidden = detail.keywords.length - shown.length;
	const section = detail.mediaType === "movie" ? "movies" : "shows";
	return (
		<ul className="flex flex-wrap gap-1.5 mb-4" aria-label="Themes">
			{shown.map((keyword) => (
				<li key={keyword}>
					<Link
						href={`/watch/${section}?keyword=${encodeURIComponent(keyword)}`}
						className="watch-focus inline-block px-2 py-0.5 rounded-full border border-white/20 text-white/70 text-xs hover:bg-white/15 hover:text-white transition"
					>
						{keyword}
					</Link>
				</li>
			))}
			{hidden > 0 && (
				<li>
					<button
						type="button"
						onClick={() => setAll(true)}
						className="watch-focus px-2 py-0.5 rounded-full border border-white/20 text-white text-xs font-semibold hover:bg-white/15 transition cursor-pointer"
						aria-label={`Show ${hidden} more themes`}
					>
						+{hidden}
					</button>
				</li>
			)}
		</ul>
	);
}

export default function WatchDetailView({
	mediaType,
	id,
}: {
	mediaType: DetailMediaType;
	id: number;
}) {
	const {
		data: detail,
		isPending,
		isError,
	} = useQuery({
		queryKey: [WATCH_QUERY_KEY, "item", mediaType, id],
		queryFn: () => getWatchDetail(mediaType, id),
		staleTime: 30_000,
	});

	if (isPending) {
		return (
			<div
				className="flex items-center justify-center"
				style={{ minHeight: "100vh" }}
			>
				<Loader2 className="w-12 h-12 animate-spin text-muted-foreground" />
			</div>
		);
	}
	if (isError || !detail) {
		return (
			<div
				className="flex flex-col items-center justify-center gap-4 text-center px-4"
				style={{ minHeight: "100vh" }}
			>
				<p className="text-lg text-muted-foreground">
					This title is not available.
				</p>
				<Link
					href="/watch"
					data-spatial-default
					className="watch-focus px-5 py-3 rounded-lg bg-primary text-primary-foreground font-semibold hover:opacity-90 transition"
				>
					Go to Home
				</Link>
			</div>
		);
	}

	const backdrop = watchImageUrl(
		detail.backdropPath ?? detail.posterPath,
		"w1280",
	);
	const poster = watchImageUrl(detail.posterPath, "w500");
	const logo = watchImageUrl(detail.logoPath, "w500");
	const runtime = formatRuntime(detail.runtime);
	const percent = progressPercent(detail.progress);
	const square = detail.mediaType === "album";

	return (
		<div className="pb-16">
			<section
				className="relative w-full overflow-hidden"
				style={{ minHeight: "min(80vh, 760px)" }}
			>
				{backdrop && (
					// eslint-disable-next-line @next/next/no-img-element -- backdrop sized for the hero
					<img
						src={backdrop}
						alt=""
						className="absolute inset-0 w-full h-full object-cover"
						style={
							square
								? {
										filter: "blur(24px)",
										transform: "scale(1.1)",
										opacity: 0.6,
									}
								: undefined
						}
					/>
				)}
				<div className="watch-hero-shade absolute inset-0" />
				<div
					className="relative flex items-end gap-8"
					style={{
						minHeight: "min(80vh, 760px)",
						padding: "96px var(--watch-gutter) 40px",
					}}
				>
					{square && poster && (
						// eslint-disable-next-line @next/next/no-img-element -- album cover
						<img
							src={poster}
							alt=""
							className="hidden md:block rounded-xl shadow-2xl object-cover"
							style={{
								width: "clamp(180px, 22vw, 320px)",
								aspectRatio: "1 / 1",
							}}
						/>
					)}
					<div className="min-w-0" style={{ maxWidth: 900 }}>
						{logo ? (
							// eslint-disable-next-line @next/next/no-img-element -- title logo from TMDB
							<img
								src={logo}
								alt={detail.title}
								className="mb-4 object-contain object-left"
								style={{
									maxHeight: 150,
									maxWidth: "min(80vw, 560px)",
								}}
							/>
						) : (
							<h1
								className="font-bold text-white mb-3"
								style={{
									fontSize: "clamp(2rem, 5vw, 4rem)",
									lineHeight: 1.05,
								}}
							>
								{detail.title}
							</h1>
						)}
						{detail.artist && (
							<p className="text-xl text-white/80 mb-2">
								{detail.artist}
							</p>
						)}
						<div
							className="flex flex-wrap items-center gap-3 text-white/80 mb-3"
							style={{ fontSize: "1.05rem" }}
						>
							{detail.year && <span>{detail.year}</span>}
							{detail.certification && (
								<span className="px-2 py-0.5 rounded-md border border-white/40 text-sm font-semibold">
									{detail.certification}
								</span>
							)}
							{runtime && <span>{runtime}</span>}
							{detail.rating !== null && detail.rating > 0 && (
								<span className="inline-flex items-center gap-1">
									<Star className="w-4 h-4 text-yellow-500" />
									{detail.rating.toFixed(1)}
								</span>
							)}
							{detail.badges.map((badge) => (
								<span
									key={badge}
									className="px-2 py-0.5 rounded-md border border-white/40 text-sm font-semibold"
								>
									{badge}
								</span>
							))}
							<EndsAt detail={detail} />
						</div>
						{detail.genres.length > 0 && (
							<ul
								className="flex flex-wrap gap-2 mb-2"
								aria-label="Genres"
							>
								{detail.genres.map((genre) => (
									<li
										key={genre}
										className="px-3 py-1 rounded-full bg-white/15 text-white text-sm font-medium"
									>
										{genre}
									</li>
								))}
							</ul>
						)}
						<KeywordChips detail={detail} />
						{detail.tagline && (
							<p
								className="text-white/90 italic mb-2"
								style={{
									fontSize: "clamp(1rem, 1.3vw, 1.25rem)",
								}}
							>
								{detail.tagline}
							</p>
						)}
						{detail.overview && (
							<p
								className="text-white/85 mb-6"
								style={{
									fontSize: "clamp(1rem, 1.3vw, 1.25rem)",
									maxWidth: 760,
								}}
							>
								{detail.overview}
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
						<PlayActions detail={detail} />
						<ArrivingBanner
							mediaType={detail.mediaType}
							mediaId={detail.id}
						/>
						<DiscoveryDetailExtras detail={detail} />
						{(detail.mediaType === "show" ||
							detail.mediaType === "anime") && (
							<ShowPlaybackChoices detail={detail} />
						)}
					</div>
				</div>
			</section>

			<div
				className="flex flex-col gap-10 mt-6"
				style={{ paddingInline: "var(--watch-gutter)" }}
			>
				{(detail.mediaType === "show" ||
					detail.mediaType === "anime") && (
					<SeasonsSection detail={detail} />
				)}
				{detail.mediaType === "album" && (
					<ListeningPanel
						kind="album"
						id={detail.id}
						title={detail.title}
						variant="watch"
					/>
				)}
				{detail.mediaType === "album" && <TrackList detail={detail} />}
				{detail.mediaType === "album" && (
					<SoundtrackFor albumId={detail.id} variant="watch" />
				)}
				<CastRow detail={detail} />
				<Crew detail={detail} />
				<MoreLikeThis detail={detail} />
				<DetailExtras detail={detail} />
				{detail.collections.length > 0 && (
					<section aria-label="Collections" className="space-y-3">
						<h2 className="text-2xl font-semibold">Part of</h2>
						<div className="flex flex-wrap gap-3">
							{detail.collections.map((collection) => (
								<Link
									key={collection.id}
									href={`/watch/collections/${collection.id}`}
									className="watch-focus px-4 py-2 rounded-lg bg-muted hover:bg-accent transition font-medium"
								>
									{collection.name}
								</Link>
							))}
						</div>
					</section>
				)}
				<TitleMoments detail={detail} />
				{(detail.mediaType === "movie" ||
					detail.mediaType === "show") && (
					<SoundtrackRow
						mediaType={detail.mediaType}
						mediaId={detail.id}
						variant="watch"
					/>
				)}
			</div>
		</div>
	);
}
