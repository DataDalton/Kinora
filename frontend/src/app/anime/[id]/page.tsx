"use client";

import Image from "next/image";
import { usePermissions } from "@/contexts/PermissionContext";
import { useState } from "react";
import { useParams, useRouter } from "next/navigation";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { useToast } from "@/components/toast/ToastProvider";
import { apiErrorMessage } from "@/lib/apiError";
import { api } from "@/lib/api";
import { invalidateMediaItem } from "@/lib/mediaQueries";
import PageHeader from "@/components/PageHeader";
import { isMissing, LoadError } from "@/components/ListState";
import {
	DETAIL_LAYOUT_CLASS,
	DETAIL_PANELS_CLASS,
	fullRowStyle,
	pageWidthClass,
	posterGridStyle,
} from "@/lib/pageLayout";
import { arrangeDetailPanels } from "@/lib/detailPanels";
import { watchImageUrl } from "@/lib/api/watch";
import DeleteConfirmModal from "@/components/DeleteConfirmModal";
import InteractiveSearchModal from "@/components/InteractiveSearchModal";
import FixMatchModal from "@/components/FixMatchModal";
import ManualImportModal from "@/components/ManualImportModal";
import MonitoringOptionsDropdown, {
	type SeriesChoice,
} from "@/components/MonitoringOptionsDropdown";
import DownloadHistoryPanel from "@/components/DownloadHistoryPanel";
import MeshHintsPanel from "@/components/MeshHintsPanel";
import FileQualityInfo from "@/components/FileQualityInfo";
import AnimeSeasonDownloads from "@/components/offline/AnimeSeasonDownloads";
import TagsEditor from "@/components/TagsEditor";
import CastCrewSection from "@/components/CastCrewSection";
import {
	ArrowLeft,
	Eye,
	Trash2,
	RefreshCw,
	Search,
	ExternalLink,
	Upload,
	FileSearch,
	Download,
	Clock,
	Calendar,
	Star,
	Film,
	Tv,
	Play,
	ScanLine,
	Check,
	X,
} from "lucide-react";
import Link from "next/link";
import GenreChips from "@/components/GenreChips";
import { genreListHref } from "@/lib/genres";
import { formatBytes } from "@/lib/format";
import { MediaStatusBadge } from "@/components/StatusBadge";
import {
	EpisodePlayControls,
	ShowPlayButton,
	useSeriesProgress,
	WatchProgressBar,
} from "@/components/player/PlayButtons";
import MediaAnalysisButton from "@/components/MediaAnalysisButton";
import { progressKey } from "@/lib/api/playback";

interface Anime {
	id: number;
	keywords?: string[] | null;
	title: string;
	original_title: string;
	overview: string;
	poster_path: string | null;
	backdrop_path: string | null;
	release_date: string;
	genres: { id?: number; name: string }[] | string[];
	rating: number;
	vote_count: number | null;
	popularity: number;
	status: string;
	monitored: boolean;
	upgrade_allowed: boolean | null;
	has_file: boolean;
	episodes: number | null;
	duration: number | null;
	season_year: number | null;
	season_period: string | null;
	format: string | null;
	source: string | null;
	studios: string[] | null;
	is_adult: boolean;
	absolute_numbering: boolean;
	episode_monitoring: string;
	anilist_id: number | null;
	mal_id: number | null;
	root_folder_path: string | null;
}

interface Character {
	id: number;
	name: string;
	image: string | null;
}

interface Staff {
	id: number;
	name: string;
	role: string;
}

interface AnimeSeason {
	id: number;
	title: string;
	original_title: string | null;
	poster_path: string | null;
	backdrop_path: string | null;
	release_date: string | null;
	season_year: number | null;
	season_period: string | null;
	season_order: number | null;
	episodes: number | null;
	status: string;
	monitored: boolean;
	has_file: boolean;
	anilist_id: number | null;
	rating: number | null;
}

interface Episode {
	id: number;
	anime_id: number;
	episode_number: number;
	season_number: number | null;
	season_episode: number | null;
	title: string | null;
	air_date: string | null;
	monitored: boolean;
	has_file: boolean;
	file_path: string | null;
	file_size: number | null;
	quality_detected: string | null;
}

interface FileInfo {
	file_path: string;
	file_name: string;
	file_size: number | null;
	quality: string | null;
	resolution: string | null;
	codec: string | null;
	audio_codec: string | null;
	audio_channels: string | null;
	container: string | null;
	bit_depth: string | null;
	hdr: boolean;
	created_at: string | null;
}

export default function AnimeDetailPage() {
	const params = useParams();
	const router = useRouter();
	const animeId = parseInt(params.id as string);
	const queryClient = useQueryClient();
	const toast = useToast();

	const [showDeleteModal, setShowDeleteModal] = useState(false);
	const [showInteractiveSearch, setShowInteractiveSearch] = useState(false);
	// The release title a better-release hint opened the interactive search with.
	const [hintQuery, setHintQuery] = useState<string | null>(null);
	const [showManualImport, setShowManualImport] = useState(false);
	const [showFixMatch, setShowFixMatch] = useState(false);
	const { canManage: canManageMedia, hasPermission } = usePermissions();
	const canPlayAnime = hasPermission("anime.play");
	const [expandedEpisodes, setExpandedEpisodes] = useState(true);

	const {
		data: anime,
		isLoading: animeLoading,
		error: animeError,
		refetch: refetchAnime,
		isFetching: animeFetching,
	} = useQuery({
		queryKey: ["anime", animeId],
		queryFn: async () => {
			const response = await api.get(`/anime/${animeId}`);
			return response.data as Anime;
		},
	});

	const { data: credits } = useQuery({
		queryKey: ["anime-credits", animeId],
		queryFn: async () => {
			const response = await api.get(`/anime/${animeId}/credits`);
			return response.data as {
				characters: Character[];
				staff: Staff[];
				studios: string[];
			};
		},
		enabled: !!anime?.anilist_id,
	});

	const { data: episodesData } = useQuery({
		queryKey: ["anime-episodes", animeId],
		queryFn: async () => {
			const response = await api.get(`/anime/${animeId}/episodes`);
			return response.data as {
				episodes: Episode[];
				total_episodes: number;
				absolute_numbering: boolean;
			};
		},
	});

	const { data: episodeProgress } = useSeriesProgress(
		"anime",
		animeId,
		canPlayAnime && expandedEpisodes,
	);

	const { data: files } = useQuery({
		queryKey: ["files", "anime", animeId],
		queryFn: async () => {
			const response = await api.get(`/files/anime/${animeId}`);
			return response.data as {
				files: FileInfo[];
				download_mode?: string;
				quality_cutoff?: {
					meets_cutoff: boolean;
					current_quality: string | null;
					cutoff_quality: string;
					upgrade_allowed: boolean;
				};
			};
		},
		enabled: !!anime?.has_file,
	});

	const { data: seasonsData } = useQuery({
		queryKey: ["anime-seasons", animeId],
		queryFn: async () => {
			const response = await api.get(`/anime/${animeId}/seasons`);
			return response.data as {
				seasons: AnimeSeason[];
				total_seasons: number;
				series_title: string;
			};
		},
	});

	const searchDownloadMutation = useMutation({
		mutationFn: async () => {
			const response = await api.post(`/search/search-download`, {
				media_type: "anime",
				media_id: animeId,
			});
			return response.data;
		},
		onSuccess: () => {
			toast.success(
				"Search started. A download begins when a release is found.",
			);
			invalidateMediaItem(queryClient, "anime", animeId);
		},
		onError: (error) => {
			toast.error(apiErrorMessage(error, "Could not start the search"));
		},
	});

	const refreshMetadataMutation = useMutation({
		meta: {
			successMessage: "Metadata refreshed",
			errorTitle: "Couldn't refresh the metadata",
		},
		mutationFn: async () => {
			const response = await api.post(
				`/anime/${animeId}/refresh-metadata`,
			);
			return response.data;
		},
		onSuccess: () => {
			invalidateMediaItem(queryClient, "anime", animeId);
			queryClient.invalidateQueries({
				queryKey: ["anime-credits", animeId],
			});
		},
	});

	const rescanFilesMutation = useMutation({
		meta: {
			successMessage: "Files scanned again",
			errorTitle: "Couldn't scan the files",
		},
		mutationFn: async () => {
			const response = await api.post(`/anime/${animeId}/rescan`);
			return response.data;
		},
		onSuccess: () => {
			invalidateMediaItem(queryClient, "anime", animeId);
			queryClient.invalidateQueries({
				queryKey: ["files", "anime", animeId],
			});
		},
	});

	const deleteAnimeMutation = useMutation({
		meta: {
			successMessage: "Removed from your library",
			errorTitle: "Couldn't remove the anime",
		},
		mutationFn: async (deleteFiles: boolean) => {
			const response = await api.delete(
				`/anime/${animeId}/delete?delete_files=${deleteFiles}`,
			);
			return response.data;
		},
		onSuccess: () => {
			queryClient.invalidateQueries({ queryKey: ["anime"] });
			queryClient.invalidateQueries({ queryKey: ["recent-all"] });
			router.push("/anime");
		},
	});

	const toggleEpisodeMonitorMutation = useMutation({
		meta: {
			errorTitle: "Couldn't change the episode",
		},
		mutationFn: async ({
			episodeNumber,
			monitored,
		}: {
			episodeNumber: number;
			monitored: boolean;
		}) => {
			const response = await api.put(
				`/anime/${animeId}/episodes/${episodeNumber}`,
				null,
				{
					params: { monitored },
				},
			);
			return response.data;
		},
		onSuccess: () => {
			queryClient.invalidateQueries({
				queryKey: ["anime-episodes", animeId],
			});
		},
	});

	const getPosterUrl = (path: string | null) => {
		if (!path) return "/placeholder-poster.svg";
		if (path.startsWith("http")) return path;
		return `https://image.tmdb.org/t/p/w500${path}`;
	};

	const formatDuration = (minutes: number | null) => {
		if (!minutes) return "Unknown";
		return `${minutes} min/ep`;
	};

	const getFormatBadge = (format: string | null) => {
		if (!format) return null;
		const colors: Record<string, string> = {
			TV: "bg-blue-500/20 text-blue-400 border-blue-500/50",
			TV_SHORT: "bg-cyan-500/20 text-cyan-400 border-cyan-500/50",
			MOVIE: "bg-purple-500/20 text-purple-400 border-purple-500/50",
			SPECIAL: "bg-orange-500/20 text-orange-400 border-orange-500/50",
			OVA: "bg-pink-500/20 text-pink-400 border-pink-500/50",
			ONA: "bg-green-500/20 text-green-400 border-green-500/50",
			MUSIC: "bg-yellow-500/20 text-yellow-400 border-yellow-500/50",
		};
		return (
			<span
				className={`px-2 py-1 text-xs rounded border font-medium ${colors[format] || "bg-gray-500/20 text-gray-400 border-gray-500/50"}`}
			>
				{format.replace("_", " ")}
			</span>
		);
	};

	const parseGenres = (genres: Anime["genres"]): string[] => {
		if (!genres) return [];
		if (Array.isArray(genres)) {
			return genres.map((g) => (typeof g === "string" ? g : g.name));
		}
		if (typeof genres === "string") {
			try {
				const parsed = JSON.parse(genres);
				return Array.isArray(parsed)
					? parsed.map((g: any) =>
							typeof g === "string" ? g : g.name,
						)
					: [];
			} catch {
				return [];
			}
		}
		return [];
	};

	const parseStudios = (studios: Anime["studios"]): string[] => {
		if (!studios) return [];
		if (Array.isArray(studios)) {
			return studios.filter((s) => typeof s === "string") as string[];
		}
		if (typeof studios === "string") {
			try {
				const parsed = JSON.parse(studios);
				return Array.isArray(parsed) ? parsed : [];
			} catch {
				return [];
			}
		}
		return [];
	};

	const handleDeleteConfirm = (deleteFiles: boolean) => {
		setShowDeleteModal(false);
		deleteAnimeMutation.mutate(deleteFiles);
	};

	const handleMonitoringUpdate = () => {
		invalidateMediaItem(queryClient, "anime", animeId);
	};

	const generateEpisodeList = () => {
		if (!anime?.episodes) return [];
		const episodes = episodesData?.episodes || [];
		const episodeMap = new Map(
			episodes.map((ep) => [ep.episode_number, ep]),
		);

		return Array.from({ length: anime.episodes }, (_, i) => {
			const epNum = i + 1;
			const existing = episodeMap.get(epNum);
			return (
				existing || {
					episode_number: epNum,
					title: null,
					monitored: true,
					has_file: false,
					file_path: null,
					file_size: null,
					quality_detected: null,
				}
			);
		});
	};

	if (animeLoading) {
		return (
			<div className="min-h-screen">
				<PageHeader
					title="Loading..."
					description="Loading anime details"
					gradientFrom="pink-600/10"
					gradientVia="purple-600/10"
					gradientTo="red-600/10"
					width="wide"
				/>
				<div className={`${pageWidthClass("wide")} py-8`}>
					<div className="flex items-center justify-center py-12">
						<div className="w-8 h-8 border-2 border-primary border-t-transparent rounded-full animate-spin" />
					</div>
				</div>
			</div>
		);
	}

	if (!anime) {
		const loadFailed = animeError !== null && !isMissing(animeError);
		return (
			<div className="min-h-screen">
				<PageHeader
					title={loadFailed ? "Anime" : "Not Found"}
					description={
						loadFailed
							? "The anime could not be loaded"
							: "Anime not found"
					}
					gradientFrom="pink-600/10"
					gradientVia="purple-600/10"
					gradientTo="red-600/10"
					width="wide"
				/>
				<div className={`${pageWidthClass("wide")} py-8`}>
					{loadFailed ? (
						<LoadError
							what="this anime"
							error={animeError}
							onRetry={() => refetchAnime()}
							isRetrying={animeFetching}
						/>
					) : (
						<div className="text-center py-12">
							<p className="text-muted-foreground mb-4">
								Anime not found
							</p>
							<Link
								href="/anime"
								className="inline-flex items-center gap-2 px-6 py-3 bg-primary text-primary-foreground rounded-lg hover:opacity-90 transition font-medium"
							>
								<ArrowLeft className="w-5 h-5" />
								Back to Anime
							</Link>
						</div>
					)}
				</div>
			</div>
		);
	}

	const genres = parseGenres(anime.genres);
	const studios = parseStudios(anime.studios);
	const episodeList = generateEpisodeList();
	const downloadedCount = episodeList.filter((ep) => ep.has_file).length;

	return (
		<div className="min-h-screen">
			<div className="relative z-10">
				<PageHeader
					title={anime.title}
					description={`${anime.season_year || ""} ${anime.season_period || ""} • ${anime.episodes || "?"} episodes`.trim()}
					gradientFrom="pink-600/10"
					gradientVia="purple-600/10"
					gradientTo="red-600/10"
					width="wide"
					backdropUrl={watchImageUrl(anime.backdrop_path, "w1280")}
				>
					<Link
						href="/anime"
						className="flex items-center gap-2 px-4 py-2 bg-card text-foreground border-2 border-border rounded-lg hover:bg-accent transition font-medium"
					>
						<ArrowLeft className="w-4 h-4" />
						Back to Anime
					</Link>
				</PageHeader>

				<div className={`${pageWidthClass("wide")} py-8`}>
					<div className={DETAIL_LAYOUT_CLASS}>
						{/* Left Column - Poster & Actions */}
						<div className="space-y-6">
							<div className="bg-card text-card-foreground rounded-lg shadow border-2 border-border overflow-hidden sticky top-8">
								<div className="relative aspect-[2/3]">
									<Image
										src={getPosterUrl(anime.poster_path)}
										alt={anime.title}
										className="w-full h-full object-cover"
										width={500}
										height={750}
									/>
									{anime.monitored && (
										<div className="absolute top-4 right-4 bg-primary text-primary-foreground p-2 rounded-lg shadow-lg">
											<Eye className="w-5 h-5" />
										</div>
									)}
									{anime.is_adult && (
										<div className="absolute top-4 left-4 bg-red-600 text-white px-2 py-1 rounded-lg text-xs font-bold shadow-lg">
											18+
										</div>
									)}
								</div>
								<div className="p-6 space-y-4">
									<div>
										<h2 className="text-2xl font-bold mb-1">
											{anime.title}
										</h2>
										{anime.original_title &&
											anime.original_title !==
												anime.title && (
												<p className="text-sm text-muted-foreground italic mb-2">
													{anime.original_title}
												</p>
											)}
									</div>

									{/* Format & Genres. Genres link to the filtered library. */}
									<div className="flex flex-wrap gap-2">
										{getFormatBadge(anime.format)}
										{genres
											.slice(0, 3)
											.map((genre, idx) => (
												<Link
													key={idx}
													href={genreListHref(
														"anime",
														genre,
													)}
													className="px-2 py-1 text-xs rounded bg-accent text-accent-foreground font-medium hover:bg-primary/20 transition"
												>
													{genre}
												</Link>
											))}
									</div>

									{/* Themes */}
									<GenreChips
										library="anime"
										genres={[]}
										keywords={anime.keywords}
									/>

									{/* Studios */}
									{studios.length > 0 && (
										<p className="text-sm text-muted-foreground">
											Studio:{" "}
											<span className="text-foreground font-medium">
												{studios.join(", ")}
											</span>
										</p>
									)}

									{/* Anime Details */}
									<div className="space-y-2 text-sm">
										<div className="flex justify-between items-center">
											<span className="flex items-center gap-2 text-muted-foreground">
												<Calendar className="w-4 h-4" />
												Season
											</span>
											<span className="font-medium">
												{anime.season_period || ""}{" "}
												{anime.season_year || "Unknown"}
											</span>
										</div>
										<div className="flex justify-between items-center">
											<span className="flex items-center gap-2 text-muted-foreground">
												<Tv className="w-4 h-4" />
												Episodes
											</span>
											<span className="font-medium">
												{downloadedCount} /{" "}
												{anime.episodes || "?"}
											</span>
										</div>
										<div className="flex justify-between items-center">
											<span className="flex items-center gap-2 text-muted-foreground">
												<Clock className="w-4 h-4" />
												Duration
											</span>
											<span className="font-medium">
												{formatDuration(anime.duration)}
											</span>
										</div>
										<div className="flex justify-between items-center">
											<span className="flex items-center gap-2 text-muted-foreground">
												<Star className="w-4 h-4" />
												Rating
											</span>
											<span className="font-medium">
												{anime.rating
													? `${anime.rating.toFixed(1)} / 10`
													: "N/A"}
											</span>
										</div>
										{anime.source && (
											<div className="flex justify-between items-center">
												<span className="flex items-center gap-2 text-muted-foreground">
													<Film className="w-4 h-4" />
													Source
												</span>
												<span className="font-medium capitalize">
													{anime.source
														.toLowerCase()
														.replace("_", " ")}
												</span>
											</div>
										)}
									</div>

									{/* Status & Monitoring */}
									<div className="py-3 border-y border-border space-y-3">
										<div className="flex justify-between items-center">
											<span className="text-sm text-muted-foreground">
												Status
											</span>
											{
												<MediaStatusBadge
													status={anime.status}
													hasFile={anime.has_file}
													size="large"
												/>
											}
										</div>
										<div className="flex justify-between items-center gap-3">
											<span className="text-sm text-muted-foreground">
												Monitoring
											</span>
											<MonitoringOptionsDropdown
												mediaType="anime"
												mediaId={anime.id}
												section="monitoring"
												currentState={{
													monitored: anime.monitored,
													upgradeAllowed:
														anime.upgrade_allowed,
													seriesChoice:
														anime.episode_monitoring as SeriesChoice,
												}}
												onUpdate={
													handleMonitoringUpdate
												}
											/>
										</div>
										<div className="flex justify-between items-center gap-3">
											<span className="text-sm text-muted-foreground">
												Quality Upgrades
											</span>
											<MonitoringOptionsDropdown
												mediaType="anime"
												mediaId={anime.id}
												section="upgrades"
												currentState={{
													monitored: anime.monitored,
													upgradeAllowed:
														anime.upgrade_allowed,
													seriesChoice:
														anime.episode_monitoring as SeriesChoice,
												}}
												onUpdate={
													handleMonitoringUpdate
												}
											/>
										</div>
									</div>

									{/* Action Buttons */}
									<div className="space-y-2">
										<ShowPlayButton
											showType="anime"
											showId={anime.id}
										/>
										<button
											onClick={() =>
												setShowInteractiveSearch(true)
											}
											className="w-full flex items-center justify-center gap-2 px-4 py-3 bg-primary text-primary-foreground rounded-lg hover:opacity-90 transition font-medium cursor-pointer"
										>
											<Search className="w-5 h-5" />
											Interactive Search
										</button>

										<button
											onClick={() =>
												searchDownloadMutation.mutate()
											}
											disabled={
												searchDownloadMutation.isPending ||
												anime.status === "downloading"
											}
											className="w-full flex items-center justify-center gap-2 px-4 py-3 bg-green-600 text-white rounded-lg hover:bg-green-700 cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed transition font-medium"
										>
											<Download className="w-5 h-5" />
											{searchDownloadMutation.isPending
												? "Searching..."
												: "Auto Search & Download"}
										</button>

										{canManageMedia("anime") && (
											<>
												<button
													onClick={() =>
														setShowManualImport(
															true,
														)
													}
													className="w-full flex items-center justify-center gap-2 px-4 py-3 bg-card text-foreground border-2 border-border rounded-lg hover:bg-accent transition font-medium cursor-pointer"
												>
													<Upload className="w-5 h-5" />
													Manual Import
												</button>
												<button
													onClick={() =>
														setShowFixMatch(true)
													}
													className="w-full flex items-center justify-center gap-2 px-4 py-3 bg-card text-foreground border-2 border-border rounded-lg hover:bg-accent transition font-medium cursor-pointer"
													title="Match to another title"
												>
													<FileSearch className="w-5 h-5" />
													Fix match
												</button>
											</>
										)}

										<div className="flex gap-2">
											<button
												onClick={() =>
													refreshMetadataMutation.mutate()
												}
												disabled={
													refreshMetadataMutation.isPending
												}
												className="flex-1 flex items-center justify-center gap-2 px-4 py-3 bg-card text-foreground border-2 border-border rounded-lg hover:bg-accent transition font-medium cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
												title="Refresh metadata from AniList"
											>
												<RefreshCw
													className={`w-5 h-5 ${refreshMetadataMutation.isPending ? "animate-spin" : ""}`}
												/>
												Refresh
											</button>
											<button
												onClick={() =>
													rescanFilesMutation.mutate()
												}
												disabled={
													rescanFilesMutation.isPending
												}
												className="flex-1 flex items-center justify-center gap-2 px-4 py-3 bg-card text-foreground border-2 border-border rounded-lg hover:bg-accent transition font-medium cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
												title="Rescan files on disk"
											>
												<ScanLine
													className={`w-5 h-5 ${rescanFilesMutation.isPending ? "animate-spin" : ""}`}
												/>
												Rescan
											</button>
										</div>

										<MediaAnalysisButton
											mediaType="anime"
											mediaId={anime.id}
											title={anime.title}
											className="w-full flex items-center justify-center gap-2 px-4 py-3 bg-card text-foreground border-2 border-border rounded-lg hover:bg-accent transition font-medium cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
										/>

										<button
											onClick={() =>
												setShowDeleteModal(true)
											}
											className="w-full flex items-center justify-center gap-2 px-4 py-3 bg-destructive text-destructive-foreground rounded-lg hover:opacity-90 transition font-medium cursor-pointer"
										>
											<Trash2 className="w-5 h-5" />
											Delete Anime
										</button>
									</div>

									{/* External Links */}
									<div className="pt-4 border-t border-border">
										<h4 className="text-sm font-medium text-muted-foreground mb-2">
											External Links
										</h4>
										<div className="space-y-2">
											{anime.anilist_id && (
												<a
													href={`https://anilist.co/anime/${anime.anilist_id}`}
													target="_blank"
													rel="noopener noreferrer"
													className="flex items-center gap-2 px-3 py-2 bg-muted hover:bg-muted/80 rounded-lg transition text-sm cursor-pointer"
												>
													{/* eslint-disable-next-line @next/next/no-img-element --
                               Third party brand icon at a fixed 16px from a host that is not in
                               images.remotePatterns. Optimizing it would add a request for no gain. */}
													<img
														src="https://anilist.co/img/icons/icon.svg"
														alt="AniList"
														className="w-4 h-4"
													/>
													View on AniList
													<ExternalLink className="w-3 h-3 text-muted-foreground ml-auto" />
												</a>
											)}
											{anime.mal_id && (
												<a
													href={`https://myanimelist.net/anime/${anime.mal_id}`}
													target="_blank"
													rel="noopener noreferrer"
													className="flex items-center gap-2 px-3 py-2 bg-muted hover:bg-muted/80 rounded-lg transition text-sm cursor-pointer"
												>
													{/* eslint-disable-next-line @next/next/no-img-element --
                               Third party brand icon at a fixed 16px from a host that is not in
                               images.remotePatterns. Optimizing it would add a request for no gain. */}
													<img
														src="https://myanimelist.net/img/common/pwa/launcher-icon-0-75x.png"
														alt="MAL"
														className="w-4 h-4"
													/>
													View on MyAnimeList
													<ExternalLink className="w-3 h-3 text-muted-foreground ml-auto" />
												</a>
											)}
										</div>
									</div>
								</div>
							</div>
						</div>

						{/* Right Column - Details. Panels flow into as many columns as the width allows. */}
						<div
							className={DETAIL_PANELS_CLASS}
							ref={arrangeDetailPanels}
						>
							{/* Overview */}
							{anime.overview && (
								<div
									className="bg-card text-card-foreground rounded-lg shadow border-2 border-border p-6"
									style={fullRowStyle}
								>
									<h3 className="text-lg font-bold mb-3 flex items-center gap-2">
										<Film className="w-5 h-5" />
										Synopsis
									</h3>
									<p className="text-muted-foreground leading-relaxed max-w-5xl">
										{anime.overview}
									</p>
								</div>
							)}

							{/* Seasons (Related Anime in Series) */}
							{seasonsData && seasonsData.total_seasons > 1 && (
								<div
									className="bg-card text-card-foreground rounded-lg shadow border-2 border-border p-6"
									style={fullRowStyle}
								>
									<h3 className="text-lg font-bold mb-4 flex items-center gap-2">
										<Tv className="w-5 h-5" />
										Seasons ({seasonsData.total_seasons})
									</h3>
									<div
										className="grid gap-3"
										style={posterGridStyle}
									>
										{seasonsData.seasons.map(
											(season, index) => (
												<Link
													key={season.id}
													href={`/anime/${season.id}`}
													className={`group relative rounded-lg overflow-hidden border-2 transition ${
														season.id === animeId
															? "border-primary ring-2 ring-primary/30"
															: "border-border hover:border-primary/50"
													}`}
												>
													<div className="aspect-[2/3] relative">
														{season.poster_path ? (
															<Image
																src={
																	season.poster_path.startsWith(
																		"http",
																	)
																		? season.poster_path
																		: `https://image.tmdb.org/t/p/w300${season.poster_path}`
																}
																alt={
																	season.title
																}
																className="w-full h-full object-cover"
																width={300}
																height={450}
															/>
														) : (
															<div className="w-full h-full bg-muted flex items-center justify-center">
																<Film className="w-8 h-8 text-muted-foreground" />
															</div>
														)}
														{/* Current Season Badge */}
														{season.id ===
															animeId && (
															<div className="absolute top-2 left-2 px-2 py-1 bg-primary text-primary-foreground text-xs font-medium rounded">
																Current
															</div>
														)}
														{/* Status Badge */}
														<div className="absolute bottom-2 right-2">
															{season.has_file ? (
																<div className="p-1 bg-green-500 text-white rounded-full">
																	<Check className="w-3 h-3" />
																</div>
															) : season.monitored ? (
																<div className="p-1 bg-yellow-500 text-white rounded-full">
																	<Eye className="w-3 h-3" />
																</div>
															) : null}
														</div>
													</div>
													<div className="p-2 bg-background">
														<p
															className="text-xs font-medium truncate"
															title={season.title}
														>
															Season{" "}
															{season.season_order ||
																index + 1}
														</p>
														<p className="text-xs text-muted-foreground">
															{season.episodes
																? `${season.episodes} eps`
																: season.season_year ||
																	""}
														</p>
													</div>
												</Link>
											),
										)}
									</div>
								</div>
							)}

							{/* Episode List */}
							{episodeList.length > 0 && (
								<div
									className="bg-card text-card-foreground rounded-lg shadow border-2 border-border overflow-hidden"
									style={fullRowStyle}
								>
									<button
										onClick={() =>
											setExpandedEpisodes(
												!expandedEpisodes,
											)
										}
										className="w-full p-6 flex items-center justify-between hover:bg-accent/50 transition cursor-pointer"
									>
										<h3 className="text-lg font-bold flex items-center gap-2">
											<Play className="w-5 h-5" />
											Episodes ({downloadedCount}/
											{episodeList.length})
										</h3>
										<span
											className={`transition-transform ${expandedEpisodes ? "rotate-180" : ""}`}
										>
											<svg
												className="w-5 h-5"
												fill="none"
												stroke="currentColor"
												viewBox="0 0 24 24"
											>
												<path
													strokeLinecap="round"
													strokeLinejoin="round"
													strokeWidth={2}
													d="M19 9l-7 7-7-7"
												/>
											</svg>
										</span>
									</button>

									<AnimeSeasonDownloads
										animeId={anime.id}
										animeTitle={anime.title}
										episodes={episodesData?.episodes || []}
									/>

									{expandedEpisodes && (
										<div className="border-t border-border">
											<div className="max-h-96 overflow-y-auto">
												<table className="stack-table w-full">
													<thead className="bg-accent/50 sticky top-0">
														<tr>
															<th className="px-4 py-2 text-left text-xs font-medium text-muted-foreground uppercase">
																#
															</th>
															<th className="px-4 py-2 text-left text-xs font-medium text-muted-foreground uppercase">
																Title
															</th>
															<th className="px-4 py-2 text-center text-xs font-medium text-muted-foreground uppercase">
																Status
															</th>
															<th className="px-4 py-2 text-center text-xs font-medium text-muted-foreground uppercase">
																Monitor
															</th>
															{canPlayAnime && (
																<th className="px-4 py-2 text-center text-xs font-medium text-muted-foreground uppercase">
																	Play
																</th>
															)}
														</tr>
													</thead>
													<tbody className="divide-y divide-border">
														{episodeList.map(
															(episode) => (
																<tr
																	key={
																		episode.episode_number
																	}
																	className="hover:bg-accent/30 transition"
																>
																	<td className="px-4 py-3 text-sm font-mono">
																		{
																			episode.episode_number
																		}
																	</td>
																	<td className="px-4 py-3 text-sm">
																		{episode.title ||
																			`Episode ${episode.episode_number}`}
																		{canPlayAnime &&
																			"id" in
																				episode && (
																				<WatchProgressBar
																					progress={
																						episodeProgress?.[
																							progressKey(
																								"anime_episode",
																								episode.id,
																							)
																						]
																					}
																					className="mt-1.5"
																				/>
																			)}
																	</td>
																	<td className="px-4 py-3 text-center">
																		{episode.has_file ? (
																			<span className="inline-flex items-center gap-1 px-2 py-1 text-xs rounded bg-green-500/20 text-green-400 border border-green-500/50">
																				<Check className="w-3 h-3" />
																				Downloaded
																			</span>
																		) : (
																			<span className="inline-flex items-center gap-1 px-2 py-1 text-xs rounded bg-yellow-500/20 text-yellow-400 border border-yellow-500/50">
																				Missing
																			</span>
																		)}
																	</td>
																	<td className="px-4 py-3 text-center">
																		<button
																			onClick={() =>
																				toggleEpisodeMonitorMutation.mutate(
																					{
																						episodeNumber:
																							episode.episode_number,
																						monitored:
																							!episode.monitored,
																					},
																				)
																			}
																			disabled={
																				toggleEpisodeMonitorMutation.isPending
																			}
																			className={`p-1.5 rounded transition cursor-pointer disabled:cursor-not-allowed ${
																				episode.monitored
																					? "bg-primary/20 text-primary hover:bg-primary/30"
																					: "bg-muted text-muted-foreground hover:bg-muted/80"
																			}`}
																			title={
																				episode.monitored
																					? "Click to unmonitor"
																					: "Click to monitor"
																			}
																		>
																			{episode.monitored ? (
																				<Eye className="w-4 h-4" />
																			) : (
																				<X className="w-4 h-4" />
																			)}
																		</button>
																	</td>
																	{canPlayAnime && (
																		<td className="px-4 py-3">
																			{"id" in
																				episode && (
																				<div className="flex items-center justify-center gap-1">
																					<EpisodePlayControls
																						mediaType="anime_episode"
																						mediaId={
																							episode.id
																						}
																						hasFile={
																							episode.has_file
																						}
																						progress={
																							episodeProgress?.[
																								progressKey(
																									"anime_episode",
																									episode.id,
																								)
																							]
																						}
																						label={
																							episode.title ||
																							`Episode ${episode.episode_number}`
																						}
																					/>
																				</div>
																			)}
																		</td>
																	)}
																</tr>
															),
														)}
													</tbody>
												</table>
											</div>
										</div>
									)}
								</div>
							)}

							{/* Cast & Crew */}
							{credits &&
								(credits.characters?.length > 0 ||
									credits.staff?.length > 0) && (
									<div style={fullRowStyle}>
										<CastCrewSection
											mediaType="anime"
											cast={
												credits.characters?.map(
													(c) => ({
														id: c.id,
														name: c.name,
														character: "",
														profile_path: c.image,
														order: 0,
													}),
												) || []
											}
											crew={
												credits.staff?.map((s) => ({
													id: s.id,
													name: s.name,
													job: s.role,
													department: "Staff",
													profile_path: null,
												})) || []
											}
										/>
									</div>
								)}

							{/* File Quality Info */}
							{anime.has_file && (
								<FileQualityInfo
									mediaType="anime"
									mediaId={anime.id}
									files={files?.files || []}
									downloadMode={files?.download_mode}
									qualityCutoff={files?.quality_cutoff}
								/>
							)}

							{/* Tags */}
							<TagsEditor mediaType="anime" mediaId={anime.id} />

							{/* Better releases mesh members have */}
							<MeshHintsPanel
								mediaType="anime"
								mediaId={anime.id}
								onSearch={(query) => {
									setHintQuery(query);
									setShowInteractiveSearch(true);
								}}
							/>

							{/* Download History */}
							<DownloadHistoryPanel
								mediaType="anime"
								mediaId={anime.id}
							/>
						</div>
					</div>
				</div>
			</div>

			{/* Modals */}
			<DeleteConfirmModal
				keepsExtras
				isOpen={showDeleteModal}
				onCancel={() => setShowDeleteModal(false)}
				onConfirm={handleDeleteConfirm}
				title={anime.title}
				hasFiles={anime.has_file}
			/>

			<InteractiveSearchModal
				key={hintQuery ?? "item"}
				isOpen={showInteractiveSearch}
				onClose={() => {
					setShowInteractiveSearch(false);
					setHintQuery(null);
				}}
				mediaType="anime"
				mediaId={anime.id}
				mediaTitle={anime.title}
				mediaPoster={anime.poster_path}
				searchQuery={hintQuery ?? anime.title}
			/>

			{showFixMatch && (
				<FixMatchModal
					mediaType="anime"
					mediaId={anime.id}
					mediaTitle={anime.title}
					onClose={() => setShowFixMatch(false)}
				/>
			)}

			<ManualImportModal
				isOpen={showManualImport}
				onClose={() => setShowManualImport(false)}
				mediaType="anime"
				mediaId={anime.id}
				mediaTitle={anime.title}
				onImportComplete={() => {
					invalidateMediaItem(queryClient, "anime", animeId);
					queryClient.invalidateQueries({
						queryKey: ["files", "anime", animeId],
					});
				}}
			/>
		</div>
	);
}
