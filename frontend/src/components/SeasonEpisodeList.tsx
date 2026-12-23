"use client";

import Image from "next/image";
import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import {
	ChevronDown,
	ChevronRight,
	Eye,
	EyeOff,
	Search,
	Download,
	CheckCircle,
	XCircle,
	Clock,
	Calendar,
	HardDrive,
	Film,
	Play,
} from "lucide-react";
import { formatBytes } from "@/lib/format";
import { seasonEpisodesKey, showSeasonsKey } from "@/lib/mediaQueries";
import {
	EpisodePlayControls,
	useSeriesProgress,
	WatchProgressBar,
} from "@/components/player/PlayButtons";
import { progressKey, type WatchProgress } from "@/lib/api/playback";
import DeviceDownloadButton from "@/components/offline/DeviceDownloadButton";

interface Episode {
	id: number;
	season_number: number;
	episode_number: number;
	title: string | null;
	overview: string | null;
	still_path: string | null;
	air_date: string | null;
	runtime: number | null;
	monitored: boolean;
	has_file: boolean;
	file_path: string | null;
	file_size: number | null;
	quality_detected: string | null;
}

interface Season {
	id: number;
	season_number: number;
	title: string | null;
	overview: string | null;
	poster_path: string | null;
	air_date: string | null;
	episode_count: number | null;
	// Counted by the server, so a season shows its files before its episodes are loaded.
	episodes_total?: number;
	episodes_with_file?: number;
	monitored: boolean;
}

interface SeasonEpisodeListProps {
	showId: number;
	seasons?: Season[];
	tmdbImageBaseUrl?: string;
	onSearchSeason?: (seasonNumber: number) => void;
	onSearchEpisode?: (seasonNumber: number, episodeNumber: number) => void;
	// Shows play buttons, watch progress and the watched toggle on episode rows.
	canPlay?: boolean;
}

const TMDB_IMAGE_BASE = "https://image.tmdb.org/t/p";

const formatDate = (dateStr: string | null): string => {
	if (!dateStr) return "TBA";
	const date = new Date(dateStr);
	return date.toLocaleDateString(undefined, {
		year: "numeric",
		month: "short",
		day: "numeric",
	});
};

// Season 0 holds a show's specials.
const seasonLabel = (seasonNumber: number): string =>
	seasonNumber === 0 ? "Specials" : `Season ${seasonNumber}`;

const isAired = (dateStr: string | null): boolean => {
	if (!dateStr) return false;
	return new Date(dateStr) <= new Date();
};

interface SeasonMonitorChange {
	seasonNumber: number;
	monitored: boolean;
}

interface EpisodeMonitorChange {
	episodeId: number;
	monitored: boolean;
}

function EpisodeRow({
	episode,
	onToggleMonitor,
	onSearch,
	tmdbImageBaseUrl,
	progress,
	canPlay,
}: {
	episode: Episode;
	onToggleMonitor: (monitored: boolean) => void;
	onSearch?: () => void;
	tmdbImageBaseUrl: string;
	progress?: WatchProgress;
	canPlay: boolean;
}) {
	const aired = isAired(episode.air_date);

	return (
		<div className="relative flex items-center gap-4 p-3 hover:bg-muted/30 transition">
			{canPlay && (
				<WatchProgressBar
					progress={progress}
					className="absolute bottom-0 left-0 right-0"
				/>
			)}
			<div className="w-8 text-center">
				<span className="text-sm font-medium text-muted-foreground">
					{episode.episode_number}
				</span>
			</div>

			{episode.still_path ? (
				<Image
					src={`${tmdbImageBaseUrl}/w185${episode.still_path}`}
					alt={episode.title || `Episode ${episode.episode_number}`}
					className="w-24 h-14 rounded object-cover flex-shrink-0"
					width={185}
					height={104}
				/>
			) : (
				<div className="w-24 h-14 bg-muted rounded flex items-center justify-center flex-shrink-0">
					<Film className="w-6 h-6 text-muted-foreground" />
				</div>
			)}

			<div className="flex-1 min-w-0">
				<div className="flex items-center gap-2">
					<p className="font-medium text-sm truncate">
						{episode.title || `Episode ${episode.episode_number}`}
					</p>
					{episode.has_file ? (
						<CheckCircle className="w-4 h-4 text-green-500 flex-shrink-0" />
					) : aired ? (
						<XCircle className="w-4 h-4 text-destructive flex-shrink-0" />
					) : (
						<Clock className="w-4 h-4 text-yellow-500 flex-shrink-0" />
					)}
				</div>
				<div className="flex items-center gap-3 mt-0.5 text-xs text-muted-foreground">
					<span className="flex items-center gap-1">
						<Calendar className="w-3 h-3" />
						{formatDate(episode.air_date)}
					</span>
					{episode.runtime && <span>{episode.runtime} min</span>}
					{episode.has_file && episode.quality_detected && (
						<span className="px-1.5 py-0.5 bg-primary/20 text-primary rounded text-xs">
							{episode.quality_detected}
						</span>
					)}
					{episode.has_file && episode.file_size && (
						<span className="flex items-center gap-1">
							<HardDrive className="w-3 h-3" />
							{formatBytes(episode.file_size, "")}
						</span>
					)}
				</div>
			</div>

			<div className="flex items-center gap-1">
				{canPlay && (
					<EpisodePlayControls
						mediaType="episode"
						mediaId={episode.id}
						hasFile={episode.has_file}
						progress={progress}
						label={
							episode.title || `Episode ${episode.episode_number}`
						}
					/>
				)}
				<button
					onClick={() => onToggleMonitor(!episode.monitored)}
					className={`p-1.5 rounded transition cursor-pointer ${
						episode.monitored
							? "text-primary hover:bg-primary/20"
							: "text-muted-foreground hover:bg-muted"
					}`}
					title={episode.monitored ? "Unmonitor" : "Monitor"}
				>
					{episode.monitored ? (
						<Eye className="w-4 h-4" />
					) : (
						<EyeOff className="w-4 h-4" />
					)}
				</button>

				{onSearch && aired && !episode.has_file && (
					<button
						onClick={onSearch}
						className="p-1.5 hover:bg-muted rounded transition cursor-pointer"
						title="Search episode"
					>
						<Search className="w-4 h-4" />
					</button>
				)}
			</div>
		</div>
	);
}

// One season with its header, and its episodes while it is expanded.
function SeasonCard({
	showId,
	season,
	isExpanded,
	canPlay,
	tmdbImageBaseUrl,
	seasonTogglePending,
	onToggle,
	onSeasonMonitor,
	onEpisodeMonitor,
	onSearchSeason,
	onSearchEpisode,
}: {
	showId: number;
	season: Season;
	isExpanded: boolean;
	canPlay: boolean;
	tmdbImageBaseUrl: string;
	// A season's monitoring change is being saved, which holds every season's button.
	seasonTogglePending: boolean;
	onToggle: (seasonNumber: number) => void;
	onSeasonMonitor: (change: SeasonMonitorChange) => void;
	onEpisodeMonitor: (change: EpisodeMonitorChange) => void;
	onSearchSeason?: (seasonNumber: number) => void;
	onSearchEpisode?: (seasonNumber: number, episodeNumber: number) => void;
}) {
	const { data: episodes = [], isLoading: episodesLoading } = useQuery({
		queryKey: seasonEpisodesKey(showId, season.season_number),
		queryFn: async () => {
			const response = await api.get(
				`/shows/${showId}/seasons/${season.season_number}/episodes`,
			);
			return (response.data?.episodes ?? []) as Episode[];
		},
		enabled: isExpanded,
	});

	const { data: episodeProgress } = useSeriesProgress(
		"show",
		showId,
		canPlay && isExpanded,
	);

	// The episode list is only fetched once the season is opened. Until then the
	// season's own counts stand in.
	const episodesLoaded = episodes.length > 0;
	const downloadedCount = episodesLoaded
		? episodes.filter((e) => e.has_file).length
		: (season.episodes_with_file ?? 0);
	const totalEpisodes = episodesLoaded
		? episodes.length
		: season.episodes_total || season.episode_count;

	return (
		<div className="bg-background rounded-lg border border-border overflow-hidden">
			<div
				className="flex items-center gap-4 p-4 cursor-pointer hover:bg-muted/50 transition"
				onClick={() => onToggle(season.season_number)}
			>
				<div className="flex-shrink-0">
					{isExpanded ? (
						<ChevronDown className="w-5 h-5 text-muted-foreground" />
					) : (
						<ChevronRight className="w-5 h-5 text-muted-foreground" />
					)}
				</div>

				{season.poster_path ? (
					<Image
						src={`${tmdbImageBaseUrl}/w92${season.poster_path}`}
						alt={`Season ${season.season_number}`}
						className="w-12 h-18 rounded object-cover flex-shrink-0"
						width={48}
						height={72}
					/>
				) : (
					<div className="w-12 h-18 bg-muted rounded flex items-center justify-center flex-shrink-0">
						<Film className="w-6 h-6 text-muted-foreground" />
					</div>
				)}

				<div className="flex-1 min-w-0">
					<div className="flex items-center gap-2">
						<h3 className="font-medium">
							{seasonLabel(season.season_number)}
						</h3>
						{season.title &&
							season.title !==
								seasonLabel(season.season_number) && (
								<span className="text-sm text-muted-foreground truncate">
									- {season.title}
								</span>
							)}
					</div>
					<div className="flex items-center gap-3 mt-1 text-sm text-muted-foreground">
						<span className="flex items-center gap-1">
							<Play className="w-3 h-3" />
							{totalEpisodes} episodes
						</span>
						{season.air_date && (
							<span className="flex items-center gap-1">
								<Calendar className="w-3 h-3" />
								{formatDate(season.air_date)}
							</span>
						)}
						<span
							className={`flex items-center gap-1 ${downloadedCount === totalEpisodes ? "text-green-500" : ""}`}
						>
							<HardDrive className="w-3 h-3" />
							{downloadedCount}/{totalEpisodes}
						</span>
					</div>
				</div>

				<div
					className="flex items-center gap-2"
					onClick={(e) => e.stopPropagation()}
				>
					<button
						onClick={() =>
							onSeasonMonitor({
								seasonNumber: season.season_number,
								monitored: !season.monitored,
							})
						}
						disabled={seasonTogglePending}
						className={`p-2 rounded-lg transition cursor-pointer ${
							season.monitored
								? "bg-primary/20 text-primary hover:bg-primary/30"
								: "bg-muted text-muted-foreground hover:bg-muted/80"
						}`}
						title={
							season.monitored
								? "Unmonitor season"
								: "Monitor season"
						}
					>
						{season.monitored ? (
							<Eye className="w-4 h-4" />
						) : (
							<EyeOff className="w-4 h-4" />
						)}
					</button>

					{canPlay && (
						<DeviceDownloadButton
							variant="icon"
							target={{
								kind: "season",
								showType: "show",
								showId,
								seasonNumber: season.season_number,
							}}
							title={seasonLabel(season.season_number)}
						/>
					)}

					{onSearchSeason && (
						<button
							onClick={() => onSearchSeason(season.season_number)}
							className="p-2 bg-muted hover:bg-muted/80 rounded-lg transition cursor-pointer"
							title="Search season pack"
						>
							<Search className="w-4 h-4" />
						</button>
					)}
				</div>
			</div>

			{isExpanded && (
				<div className="border-t border-border">
					{episodesLoading ? (
						<div className="flex items-center justify-center py-8">
							<div className="w-6 h-6 border-2 border-primary border-t-transparent rounded-full animate-spin" />
						</div>
					) : episodes && episodes.length > 0 ? (
						<div className="divide-y divide-border">
							{episodes.map((episode) => (
								<EpisodeRow
									key={episode.id}
									episode={episode}
									onToggleMonitor={(monitored) =>
										onEpisodeMonitor({
											episodeId: episode.id,
											monitored,
										})
									}
									onSearch={
										onSearchEpisode
											? () =>
													onSearchEpisode(
														episode.season_number,
														episode.episode_number,
													)
											: undefined
									}
									tmdbImageBaseUrl={tmdbImageBaseUrl}
									canPlay={canPlay}
									progress={
										episodeProgress?.[
											progressKey("episode", episode.id)
										]
									}
								/>
							))}
						</div>
					) : (
						<div className="flex items-center justify-center py-8 text-muted-foreground">
							<p className="text-sm">No episodes found</p>
						</div>
					)}
				</div>
			)}
		</div>
	);
}

export default function SeasonEpisodeList({
	showId,
	seasons: initialSeasons,
	tmdbImageBaseUrl = TMDB_IMAGE_BASE,
	onSearchSeason,
	onSearchEpisode,
	canPlay = false,
}: SeasonEpisodeListProps) {
	const [expandedSeasons, setExpandedSeasons] = useState<Set<number>>(
		new Set(),
	);
	const queryClient = useQueryClient();

	// Shares the show page's seasons query, so the page's rescan, refresh and monitoring
	// handlers refetch this list too.
	const { data: seasonsResponse } = useQuery({
		queryKey: showSeasonsKey(showId),
		queryFn: async () => {
			const response = await api.get(`/shows/${showId}/seasons`);
			return response.data as {
				seasons: Season[];
				total_seasons: number;
			};
		},
	});
	const seasons = seasonsResponse?.seasons ?? initialSeasons ?? [];

	const toggleSeasonMutation = useMutation({
		meta: {
			errorTitle: "Couldn't change the season",
		},
		mutationFn: async ({
			seasonNumber,
			monitored,
		}: SeasonMonitorChange) => {
			await api.put(`/shows/${showId}/seasons/${seasonNumber}`, {
				monitored,
			});
		},
		onSuccess: () => {
			queryClient.invalidateQueries({ queryKey: showSeasonsKey(showId) });
		},
	});

	const toggleEpisodeMutation = useMutation({
		meta: {
			errorTitle: "Couldn't change the episode",
		},
		mutationFn: async ({ episodeId, monitored }: EpisodeMonitorChange) => {
			await api.put(`/shows/${showId}/episodes/${episodeId}`, {
				monitored,
			});
		},
		onSuccess: () => {
			queryClient.invalidateQueries({ queryKey: showSeasonsKey(showId) });
		},
	});

	const toggleSeason = (seasonNumber: number) => {
		const newExpanded = new Set(expandedSeasons);
		if (newExpanded.has(seasonNumber)) {
			newExpanded.delete(seasonNumber);
		} else {
			newExpanded.add(seasonNumber);
		}
		setExpandedSeasons(newExpanded);
	};

	const seasonsArray = Array.isArray(seasons) ? seasons : [];

	if (seasonsArray.length === 0) {
		return (
			<div className="bg-muted/30 rounded-lg border border-border p-8">
				<div className="flex flex-col items-center justify-center text-muted-foreground">
					<Film className="w-10 h-10 mb-2 opacity-50" />
					<p className="text-sm">No seasons found</p>
				</div>
			</div>
		);
	}

	const sortedSeasons = [...seasonsArray].sort((a, b) => {
		if (a.season_number === 0) return 1;
		if (b.season_number === 0) return -1;
		return a.season_number - b.season_number;
	});

	return (
		<div className="space-y-3">
			<div className="flex items-center justify-between">
				<h2 className="text-lg font-semibold flex items-center gap-2">
					<Film className="w-5 h-5" />
					Seasons & Episodes
				</h2>
				<span className="text-sm text-muted-foreground">
					{seasonsArray.length} season
					{seasonsArray.length !== 1 ? "s" : ""}
				</span>
			</div>

			<div className="space-y-2">
				{sortedSeasons.map((season) => (
					<SeasonCard
						key={season.id}
						showId={showId}
						season={season}
						isExpanded={expandedSeasons.has(season.season_number)}
						canPlay={canPlay}
						tmdbImageBaseUrl={tmdbImageBaseUrl}
						seasonTogglePending={toggleSeasonMutation.isPending}
						onToggle={toggleSeason}
						onSeasonMonitor={toggleSeasonMutation.mutate}
						onEpisodeMonitor={toggleEpisodeMutation.mutate}
						onSearchSeason={onSearchSeason}
						onSearchEpisode={onSearchEpisode}
					/>
				))}
			</div>
		</div>
	);
}
