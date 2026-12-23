"use client";

import Image from "next/image";
import { usePermissions } from "@/contexts/PermissionContext";
import { useState } from "react";
import { useParams, useRouter } from "next/navigation";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { useToast } from "@/components/toast/ToastProvider";
import { apiErrorMessage } from "@/lib/apiError";
import { api } from "@/lib/api";
import { invalidateMediaItem, showSeasonsKey } from "@/lib/mediaQueries";
import PageHeader from "@/components/PageHeader";
import { isMissing, LoadError } from "@/components/ListState";
import {
	DETAIL_LAYOUT_CLASS,
	DETAIL_PANELS_CLASS,
	fullRowStyle,
	pageWidthClass,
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
import { SoundtrackRow } from "@/components/music/Soundtracks";
import MeshHintsPanel from "@/components/MeshHintsPanel";
import TagsEditor from "@/components/TagsEditor";
import CastCrewSection from "@/components/CastCrewSection";
import SeasonEpisodeList from "@/components/SeasonEpisodeList";
import ShowHealthNotice from "@/components/ShowHealthNotice";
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
	Tv,
	Play,
	ScanLine,
	Building2,
} from "lucide-react";
import Link from "next/link";
import GenreChips from "@/components/GenreChips";
import { MediaStatusBadge, StatusBadge } from "@/components/StatusBadge";
import { ShowPlayButton } from "@/components/player/PlayButtons";
import MediaAnalysisButton from "@/components/MediaAnalysisButton";

interface Show {
	id: number;
	keywords?: string[] | null;
	title: string;
	original_title: string;
	overview: string;
	poster_path: string | null;
	backdrop_path: string | null;
	release_date: string;
	genres: { id: number; name: string }[] | string[];
	rating: number;
	vote_count: number | null;
	popularity: number;
	status: string;
	monitored: boolean;
	upgrade_allowed: boolean | null;
	season_monitoring: string;
	number_of_seasons: number | null;
	number_of_episodes: number | null;
	episode_run_time: number[] | string | null;
	networks:
		| { id: number; name: string; logo_path: string | null }[]
		| string
		| null;
	production_companies:
		| { id: number; name: string; logo_path: string | null }[]
		| string
		| null;
	first_air_date: string | null;
	last_air_date: string | null;
	in_production: boolean;
	tmdb_id: number | null;
	imdb_id: string | null;
	tvdb_id: number | null;
	root_folder_path: string | null;
}

interface CastMember {
	id: number;
	name: string;
	character: string;
	profile_path: string | null;
	order: number;
}

interface CrewMember {
	id: number;
	name: string;
	job: string;
	department: string;
	profile_path: string | null;
}

interface Season {
	id: number;
	show_id: number;
	season_number: number;
	title: string | null;
	overview: string | null;
	poster_path: string | null;
	air_date: string | null;
	episode_count: number | null;
	monitored: boolean;
}

export default function ShowDetailPage() {
	const params = useParams();
	const router = useRouter();
	const showId = parseInt(params.id as string);
	const queryClient = useQueryClient();
	const toast = useToast();

	const [showDeleteModal, setShowDeleteModal] = useState(false);
	const [showInteractiveSearch, setShowInteractiveSearch] = useState(false);
	// The release title a better-release hint opened the interactive search with.
	const [hintQuery, setHintQuery] = useState<string | null>(null);
	const [showManualImport, setShowManualImport] = useState(false);
	const [showFixMatch, setShowFixMatch] = useState(false);
	const { canManage: canManageMedia, hasPermission } = usePermissions();

	const {
		data: show,
		isLoading: showLoading,
		error: showError,
		refetch: refetchShow,
		isFetching: showFetching,
	} = useQuery({
		queryKey: ["show", showId],
		queryFn: async () => {
			const response = await api.get(`/shows/${showId}`);
			return response.data as Show;
		},
	});

	const { data: credits } = useQuery({
		queryKey: ["show-credits", showId],
		queryFn: async () => {
			const response = await api.get(`/shows/${showId}/credits`);
			return response.data as { cast: CastMember[]; crew: CrewMember[] };
		},
		enabled: !!show?.tmdb_id,
	});

	const { data: seasonsData } = useQuery({
		queryKey: showSeasonsKey(showId),
		queryFn: async () => {
			const response = await api.get(`/shows/${showId}/seasons`);
			return response.data as {
				seasons: Season[];
				total_seasons: number;
			};
		},
	});

	const searchDownloadMutation = useMutation({
		mutationFn: async () => {
			const response = await api.post(`/search/search-download`, {
				media_type: "show",
				media_id: showId,
			});
			return response.data;
		},
		onSuccess: () => {
			toast.success(
				"Search started. A download begins when a release is found.",
			);
			invalidateMediaItem(queryClient, "show", showId);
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
				`/shows/${showId}/refresh-metadata`,
			);
			return response.data;
		},
		onSuccess: () => {
			invalidateMediaItem(queryClient, "show", showId);
			queryClient.invalidateQueries({
				queryKey: ["show-credits", showId],
			});
		},
	});

	const rescanFilesMutation = useMutation({
		meta: {
			successMessage: "Files scanned again",
			errorTitle: "Couldn't scan the files",
		},
		mutationFn: async () => {
			const response = await api.post(`/shows/${showId}/rescan`);
			return response.data;
		},
		onSuccess: () => {
			invalidateMediaItem(queryClient, "show", showId);
		},
	});

	const deleteShowMutation = useMutation({
		meta: {
			successMessage: "Removed from your library",
			errorTitle: "Couldn't remove the show",
		},
		mutationFn: async (deleteFiles: boolean) => {
			const response = await api.delete(
				`/shows/${showId}/delete?delete_files=${deleteFiles}`,
			);
			return response.data;
		},
		onSuccess: () => {
			queryClient.invalidateQueries({ queryKey: ["shows"] });
			queryClient.invalidateQueries({ queryKey: ["recent-all"] });
			router.push("/shows");
		},
	});

	const getPosterUrl = (path: string | null, size: string = "w500") => {
		if (!path) return "/placeholder-poster.svg";
		return `https://image.tmdb.org/t/p/${size}${path}`;
	};

	const formatRuntime = (runtime: Show["episode_run_time"]) => {
		if (!runtime) return "Unknown";
		if (typeof runtime === "string") {
			try {
				const parsed = JSON.parse(runtime);
				if (Array.isArray(parsed) && parsed.length > 0) {
					return `${parsed[0]} min/ep`;
				}
			} catch {
				return "Unknown";
			}
		}
		if (Array.isArray(runtime) && runtime.length > 0) {
			return `${runtime[0]} min/ep`;
		}
		return "Unknown";
	};

	const parseGenres = (genres: Show["genres"]): string[] => {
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

	const parseNetworks = (
		networks: Show["networks"],
	): { name: string; logo_path: string | null }[] => {
		if (!networks) return [];
		if (Array.isArray(networks)) {
			return networks;
		}
		if (typeof networks === "string") {
			try {
				const parsed = JSON.parse(networks);
				return Array.isArray(parsed) ? parsed : [];
			} catch {
				return [];
			}
		}
		return [];
	};

	const handleDeleteConfirm = (deleteFiles: boolean) => {
		setShowDeleteModal(false);
		deleteShowMutation.mutate(deleteFiles);
	};

	const handleMonitoringUpdate = () => {
		invalidateMediaItem(queryClient, "show", showId);
	};

	if (showLoading) {
		return (
			<div className="min-h-screen">
				<PageHeader
					title="Loading..."
					description="Loading show details"
					gradientFrom="green-600/10"
					gradientVia="teal-600/10"
					gradientTo="cyan-600/10"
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

	if (!show) {
		const loadFailed = showError !== null && !isMissing(showError);
		return (
			<div className="min-h-screen">
				<PageHeader
					title={loadFailed ? "Show" : "Not Found"}
					description={
						loadFailed
							? "The show could not be loaded"
							: "Show not found"
					}
					gradientFrom="green-600/10"
					gradientVia="teal-600/10"
					gradientTo="cyan-600/10"
					width="wide"
				/>
				<div className={`${pageWidthClass("wide")} py-8`}>
					{loadFailed ? (
						<LoadError
							what="this show"
							error={showError}
							onRetry={() => refetchShow()}
							isRetrying={showFetching}
						/>
					) : (
						<div className="text-center py-12">
							<p className="text-muted-foreground mb-4">
								Show not found
							</p>
							<Link
								href="/shows"
								className="inline-flex items-center gap-2 px-6 py-3 bg-primary text-primary-foreground rounded-lg hover:opacity-90 transition font-medium"
							>
								<ArrowLeft className="w-5 h-5" />
								Back to Shows
							</Link>
						</div>
					)}
				</div>
			</div>
		);
	}

	const genres = parseGenres(show.genres);
	const networks = parseNetworks(show.networks);
	const creator = credits?.crew?.find((c) => c.job === "Creator");

	return (
		<div className="min-h-screen">
			<div className="relative z-10">
				<PageHeader
					title={show.title}
					description={`${show.first_air_date ? new Date(show.first_air_date).getFullYear() : "Unknown"} • ${show.number_of_seasons || "?"} Seasons • ${show.number_of_episodes || "?"} Episodes`}
					gradientFrom="green-600/10"
					gradientVia="teal-600/10"
					gradientTo="cyan-600/10"
					width="wide"
					backdropUrl={watchImageUrl(show.backdrop_path, "w1280")}
				>
					<Link
						href="/shows"
						className="flex items-center gap-2 px-4 py-2 bg-card text-foreground border-2 border-border rounded-lg hover:bg-accent transition font-medium"
					>
						<ArrowLeft className="w-4 h-4" />
						Back to Shows
					</Link>
				</PageHeader>

				<div className={`${pageWidthClass("wide")} py-8`}>
					<div className={DETAIL_LAYOUT_CLASS}>
						{/* Left Column - Poster & Actions */}
						<div className="space-y-6">
							<div className="bg-card text-card-foreground rounded-lg shadow border-2 border-border overflow-hidden sticky top-8">
								<div className="relative aspect-[2/3]">
									<Image
										src={getPosterUrl(show.poster_path)}
										alt={show.title}
										className="w-full h-full object-cover"
										width={500}
										height={750}
									/>
									{show.monitored && (
										<div className="absolute top-4 right-4 bg-primary text-primary-foreground p-2 rounded-lg shadow-lg">
											<Eye className="w-5 h-5" />
										</div>
									)}
								</div>
								<div className="p-6 space-y-4">
									<div>
										<h2 className="text-2xl font-bold mb-1">
											{show.title}
										</h2>
										{show.original_title &&
											show.original_title !==
												show.title && (
												<p className="text-sm text-muted-foreground italic mb-2">
													{show.original_title}
												</p>
											)}
										{creator && (
											<p className="text-sm text-muted-foreground">
												Created by{" "}
												<span className="text-foreground font-medium">
													{creator.name}
												</span>
											</p>
										)}
									</div>

									{/* Genres link to the filtered library, themes follow below */}
									<GenreChips
										library="shows"
										genres={genres}
										keywords={show.keywords}
									/>

									{/* Networks */}
									{networks.length > 0 && (
										<div className="flex items-center gap-2">
											<Building2 className="w-4 h-4 text-muted-foreground" />
											<span className="text-sm text-muted-foreground">
												{networks
													.map((n) => n.name)
													.join(", ")}
											</span>
										</div>
									)}

									{/* Show Details */}
									<div className="space-y-2 text-sm">
										<div className="flex justify-between items-center">
											<span className="flex items-center gap-2 text-muted-foreground">
												<Calendar className="w-4 h-4" />
												First Aired
											</span>
											<span className="font-medium">
												{show.first_air_date
													? new Date(
															show.first_air_date,
														).toLocaleDateString()
													: "Unknown"}
											</span>
										</div>
										<div className="flex justify-between items-center">
											<span className="flex items-center gap-2 text-muted-foreground">
												<Tv className="w-4 h-4" />
												Seasons
											</span>
											<span className="font-medium">
												{show.number_of_seasons || "?"}
											</span>
										</div>
										<div className="flex justify-between items-center">
											<span className="flex items-center gap-2 text-muted-foreground">
												<Play className="w-4 h-4" />
												Episodes
											</span>
											<span className="font-medium">
												{show.number_of_episodes || "?"}
											</span>
										</div>
										<div className="flex justify-between items-center">
											<span className="flex items-center gap-2 text-muted-foreground">
												<Clock className="w-4 h-4" />
												Runtime
											</span>
											<span className="font-medium">
												{formatRuntime(
													show.episode_run_time,
												)}
											</span>
										</div>
										<div className="flex justify-between items-center">
											<span className="flex items-center gap-2 text-muted-foreground">
												<Star className="w-4 h-4" />
												Rating
											</span>
											<span className="font-medium">
												{show.rating
													? `${show.rating.toFixed(1)} / 10`
													: "N/A"}
												{show.vote_count && (
													<span className="text-xs text-muted-foreground ml-1">
														(
														{show.vote_count.toLocaleString()}{" "}
														votes)
													</span>
												)}
											</span>
										</div>
									</div>

									{/* Status & Monitoring */}
									<div className="py-3 border-y border-border space-y-3">
										<div className="flex justify-between items-center">
											<span className="text-sm text-muted-foreground">
												Status
											</span>
											{show.in_production ? (
												<StatusBadge
													label="Continuing"
													tone="green"
													size="large"
												/>
											) : (
												<MediaStatusBadge
													status={show.status}
													size="large"
												/>
											)}
										</div>
										<div className="flex justify-between items-center gap-3">
											<span className="text-sm text-muted-foreground">
												Monitoring
											</span>
											<MonitoringOptionsDropdown
												mediaType="show"
												mediaId={show.id}
												section="monitoring"
												currentState={{
													monitored: show.monitored,
													upgradeAllowed:
														show.upgrade_allowed,
													seriesChoice:
														show.season_monitoring as SeriesChoice,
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
												mediaType="show"
												mediaId={show.id}
												section="upgrades"
												currentState={{
													monitored: show.monitored,
													upgradeAllowed:
														show.upgrade_allowed,
													seriesChoice:
														show.season_monitoring as SeriesChoice,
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
											showType="show"
											showId={show.id}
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
												show.status === "downloading"
											}
											className="w-full flex items-center justify-center gap-2 px-4 py-3 bg-green-600 text-white rounded-lg hover:bg-green-700 cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed transition font-medium"
										>
											<Download className="w-5 h-5" />
											{searchDownloadMutation.isPending
												? "Searching..."
												: "Auto Search & Download"}
										</button>

										{canManageMedia("shows") && (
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
												title="Refresh metadata from TMDB"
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
											mediaType="show"
											mediaId={show.id}
											title={show.title}
											className="w-full flex items-center justify-center gap-2 px-4 py-3 bg-card text-foreground border-2 border-border rounded-lg hover:bg-accent transition font-medium cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
										/>

										<button
											onClick={() =>
												setShowDeleteModal(true)
											}
											className="w-full flex items-center justify-center gap-2 px-4 py-3 bg-destructive text-destructive-foreground rounded-lg hover:opacity-90 transition font-medium cursor-pointer"
										>
											<Trash2 className="w-5 h-5" />
											Delete Show
										</button>
									</div>

									{/* External Links */}
									<div className="pt-4 border-t border-border">
										<h4 className="text-sm font-medium text-muted-foreground mb-2">
											External Links
										</h4>
										<div className="space-y-2">
											{show.tmdb_id && (
												<a
													href={`https://www.themoviedb.org/tv/${show.tmdb_id}`}
													target="_blank"
													rel="noopener noreferrer"
													className="flex items-center gap-2 px-3 py-2 bg-muted hover:bg-muted/80 rounded-lg transition text-sm cursor-pointer"
												>
													{/* eslint-disable-next-line @next/next/no-img-element --
                               Third party brand icon at a fixed 16px from a host that is not in
                               images.remotePatterns. Optimizing it would add a request for no gain. */}
													<img
														src="https://www.themoviedb.org/favicon.ico"
														alt="TMDB"
														className="w-4 h-4"
													/>
													View on TMDB
													<ExternalLink className="w-3 h-3 text-muted-foreground ml-auto" />
												</a>
											)}
											{show.imdb_id && (
												<a
													href={`https://www.imdb.com/title/${show.imdb_id}`}
													target="_blank"
													rel="noopener noreferrer"
													className="flex items-center gap-2 px-3 py-2 bg-muted hover:bg-muted/80 rounded-lg transition text-sm cursor-pointer"
												>
													{/* eslint-disable-next-line @next/next/no-img-element --
                               Third party brand icon at a fixed 16px from a host that is not in
                               images.remotePatterns. Optimizing it would add a request for no gain. */}
													<img
														src="https://www.imdb.com/favicon.ico"
														alt="IMDb"
														className="w-4 h-4"
													/>
													View on IMDb
													<ExternalLink className="w-3 h-3 text-muted-foreground ml-auto" />
												</a>
											)}
											{show.tvdb_id && (
												<a
													href={`https://thetvdb.com/series/${show.tvdb_id}`}
													target="_blank"
													rel="noopener noreferrer"
													className="flex items-center gap-2 px-3 py-2 bg-muted hover:bg-muted/80 rounded-lg transition text-sm cursor-pointer"
												>
													{/* eslint-disable-next-line @next/next/no-img-element --
                               Third party brand icon at a fixed 16px from a host that is not in
                               images.remotePatterns. Optimizing it would add a request for no gain. */}
													<img
														src="https://thetvdb.com/images/icon.png"
														alt="TVDB"
														className="w-4 h-4"
													/>
													View on TVDB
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
							{show.overview && (
								<div
									className="bg-card text-card-foreground rounded-lg shadow border-2 border-border p-6"
									style={fullRowStyle}
								>
									<h3 className="text-lg font-bold mb-3 flex items-center gap-2">
										<Tv className="w-5 h-5" />
										Overview
									</h3>
									<p className="text-muted-foreground leading-relaxed max-w-5xl">
										{show.overview}
									</p>
								</div>
							)}

							{/* Files and episodes that need a look, read only */}
							<ShowHealthNotice
								showId={show.id}
								style={fullRowStyle}
							/>

							{/* Seasons & Episodes */}
							{seasonsData && seasonsData.seasons.length > 0 && (
								<div style={fullRowStyle}>
									<SeasonEpisodeList
										showId={show.id}
										seasons={seasonsData.seasons}
										canPlay={hasPermission("shows.play")}
									/>
								</div>
							)}

							{/* Cast & Crew */}
							{credits &&
								(credits.cast?.length > 0 ||
									credits.crew?.length > 0) && (
									<div style={fullRowStyle}>
										<CastCrewSection
											mediaType="show"
											cast={credits.cast || []}
											crew={credits.crew || []}
										/>
									</div>
								)}

							{/* Tags */}
							<TagsEditor mediaType="show" mediaId={show.id} />

							{/* Better releases mesh members have */}
							<MeshHintsPanel
								mediaType="show"
								mediaId={show.id}
								onSearch={(query) => {
									setHintQuery(query);
									setShowInteractiveSearch(true);
								}}
							/>

							{/* Soundtrack albums in the music library */}
							<SoundtrackRow mediaType="show" mediaId={show.id} />

							{/* Download History */}
							<DownloadHistoryPanel
								mediaType="show"
								mediaId={show.id}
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
				title={show.title}
				hasFiles={!!show.root_folder_path}
			/>

			<InteractiveSearchModal
				key={hintQuery ?? "item"}
				isOpen={showInteractiveSearch}
				onClose={() => {
					setShowInteractiveSearch(false);
					setHintQuery(null);
				}}
				mediaType="show"
				mediaId={show.id}
				mediaTitle={show.title}
				mediaPoster={show.poster_path}
				searchQuery={hintQuery ?? show.title}
			/>

			{showFixMatch && (
				<FixMatchModal
					mediaType="show"
					mediaId={show.id}
					mediaTitle={show.title}
					onClose={() => setShowFixMatch(false)}
				/>
			)}

			<ManualImportModal
				isOpen={showManualImport}
				onClose={() => setShowManualImport(false)}
				mediaType="show"
				mediaId={show.id}
				mediaTitle={show.title}
				onImportComplete={() => {
					invalidateMediaItem(queryClient, "show", showId);
				}}
			/>
		</div>
	);
}
