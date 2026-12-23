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
import DeleteConfirmModal from "@/components/DeleteConfirmModal";
import InteractiveSearchModal from "@/components/InteractiveSearchModal";
import FixMatchModal from "@/components/FixMatchModal";
import ManualImportModal from "@/components/ManualImportModal";
import MonitoringOptionsDropdown from "@/components/MonitoringOptionsDropdown";
import DownloadHistoryPanel from "@/components/DownloadHistoryPanel";
import { SoundtrackRow } from "@/components/music/Soundtracks";
import MeshHintsPanel from "@/components/MeshHintsPanel";
import FileQualityInfo from "@/components/FileQualityInfo";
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
	Folder,
	ScanLine,
} from "lucide-react";
import Link from "next/link";
import GenreChips from "@/components/GenreChips";
import { formatBytes, formatRuntime } from "@/lib/format";
import { MediaStatusBadge } from "@/components/StatusBadge";
import { MoviePlayActions } from "@/components/player/PlayButtons";
import MediaAnalysisButton from "@/components/MediaAnalysisButton";
import {
	DETAIL_LAYOUT_CLASS,
	DETAIL_PANELS_CLASS,
	fullRowStyle,
	pageWidthClass,
} from "@/lib/pageLayout";
import { arrangeDetailPanels } from "@/lib/detailPanels";
import { watchImageUrl } from "@/lib/api/watch";

interface Movie {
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
	vote_count: number;
	popularity: number;
	status: string;
	monitored: boolean;
	upgrade_allowed: boolean | null;
	has_file: boolean;
	file_path: string | null;
	file_size: number | null;
	quality_detected: string | null;
	codec: string | null;
	resolution: string | null;
	runtime: number | null;
	tagline: string | null;
	tmdb_id: number | null;
	imdb_id: string | null;
	collection_id: number | null;
	collection_name: string | null;
	production_companies:
		| { id: number; name: string; logo_path: string | null }[]
		| null;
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

export default function MovieDetailPage() {
	const params = useParams();
	const router = useRouter();
	const movieId = parseInt(params.id as string);
	const queryClient = useQueryClient();
	const toast = useToast();

	const [showDeleteModal, setShowDeleteModal] = useState(false);
	const [showInteractiveSearch, setShowInteractiveSearch] = useState(false);
	// The release title a better-release hint opened the interactive search with.
	const [hintQuery, setHintQuery] = useState<string | null>(null);
	const [showManualImport, setShowManualImport] = useState(false);
	const [showFixMatch, setShowFixMatch] = useState(false);
	const { canManage: canManageMedia } = usePermissions();

	const {
		data: movie,
		isLoading: movieLoading,
		error: movieError,
		refetch: refetchMovie,
		isFetching: movieFetching,
	} = useQuery({
		queryKey: ["movie", movieId],
		queryFn: async () => {
			const response = await api.get(`/movies/${movieId}`);
			return response.data as Movie;
		},
	});

	const { data: credits } = useQuery({
		queryKey: ["movie-credits", movieId],
		queryFn: async () => {
			const response = await api.get(`/movies/${movieId}/credits`);
			return response.data as { cast: CastMember[]; crew: CrewMember[] };
		},
		enabled: !!movie?.tmdb_id,
	});

	const { data: files } = useQuery({
		queryKey: ["files", "movie", movieId],
		queryFn: async () => {
			const response = await api.get(`/files/movie/${movieId}`);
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
		enabled: !!movie?.has_file,
	});

	const searchDownloadMutation = useMutation({
		mutationFn: async () => {
			const response = await api.post(`/search/search-download`, {
				media_type: "movie",
				media_id: movieId,
			});
			return response.data;
		},
		onSuccess: () => {
			toast.success(
				"Search started. A download begins when a release is found.",
			);
			invalidateMediaItem(queryClient, "movie", movieId);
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
				`/movies/${movieId}/refresh-metadata`,
			);
			return response.data;
		},
		onSuccess: () => {
			invalidateMediaItem(queryClient, "movie", movieId);
			queryClient.invalidateQueries({
				queryKey: ["movie-credits", movieId],
			});
		},
	});

	const rescanFilesMutation = useMutation({
		meta: {
			successMessage: "Files scanned again",
			errorTitle: "Couldn't scan the files",
		},
		mutationFn: async () => {
			const response = await api.post(`/movies/${movieId}/rescan`);
			return response.data;
		},
		onSuccess: () => {
			invalidateMediaItem(queryClient, "movie", movieId);
			queryClient.invalidateQueries({
				queryKey: ["files", "movie", movieId],
			});
		},
	});

	const deleteMovieMutation = useMutation({
		meta: {
			successMessage: "Removed from your library",
			errorTitle: "Couldn't remove the movie",
		},
		mutationFn: async (deleteFiles: boolean) => {
			const response = await api.delete(
				`/movies/${movieId}/delete?delete_files=${deleteFiles}`,
			);
			return response.data;
		},
		onSuccess: () => {
			queryClient.invalidateQueries({ queryKey: ["movies"] });
			queryClient.invalidateQueries({ queryKey: ["recent-all"] });
			router.push("/movies");
		},
	});

	const getPosterUrl = (path: string | null, size: string = "w500") => {
		if (!path) return "/placeholder-poster.svg";
		return `https://image.tmdb.org/t/p/${size}${path}`;
	};

	const parseGenres = (genres: Movie["genres"]): string[] => {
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

	const handleDeleteConfirm = (deleteFiles: boolean) => {
		setShowDeleteModal(false);
		deleteMovieMutation.mutate(deleteFiles);
	};

	const handleMonitoringUpdate = () => {
		invalidateMediaItem(queryClient, "movie", movieId);
	};

	if (movieLoading) {
		return (
			<div className="min-h-screen">
				<PageHeader
					title="Loading..."
					description="Loading movie details"
					gradientFrom="blue-600/10"
					gradientVia="purple-600/10"
					gradientTo="pink-600/10"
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

	if (!movie) {
		const loadFailed = movieError !== null && !isMissing(movieError);
		return (
			<div className="min-h-screen">
				<PageHeader
					title={loadFailed ? "Movie" : "Not Found"}
					description={
						loadFailed
							? "The movie could not be loaded"
							: "Movie not found"
					}
					gradientFrom="blue-600/10"
					gradientVia="purple-600/10"
					gradientTo="pink-600/10"
					width="wide"
				/>
				<div className={`${pageWidthClass("wide")} py-8`}>
					{loadFailed ? (
						<LoadError
							what="this movie"
							error={movieError}
							onRetry={() => refetchMovie()}
							isRetrying={movieFetching}
						/>
					) : (
						<div className="text-center py-12">
							<p className="text-muted-foreground mb-4">
								Movie not found
							</p>
							<Link
								href="/movies"
								className="inline-flex items-center gap-2 px-6 py-3 bg-primary text-primary-foreground rounded-lg hover:opacity-90 transition font-medium"
							>
								<ArrowLeft className="w-5 h-5" />
								Back to Movies
							</Link>
						</div>
					)}
				</div>
			</div>
		);
	}

	const genres = parseGenres(movie.genres);
	const director = credits?.crew?.find((c) => c.job === "Director");

	return (
		<div className="min-h-screen">
			<div>
				<PageHeader
					title={movie.title}
					description={
						movie.tagline ||
						`${movie.release_date ? new Date(movie.release_date).getFullYear() : "Unknown"} • ${formatRuntime(movie.runtime)}`
					}
					gradientFrom="blue-600/10"
					gradientVia="purple-600/10"
					gradientTo="pink-600/10"
					width="wide"
					backdropUrl={watchImageUrl(movie.backdrop_path, "w1280")}
				>
					<Link
						href="/movies"
						className="flex items-center gap-2 px-4 py-2 bg-card text-foreground border-2 border-border rounded-lg hover:bg-accent transition font-medium"
					>
						<ArrowLeft className="w-4 h-4" />
						Back to Movies
					</Link>
				</PageHeader>

				<div className={`${pageWidthClass("wide")} py-8`}>
					<div className={DETAIL_LAYOUT_CLASS}>
						{/* Left Column - Poster and Status */}
						<div className="space-y-6">
							<div className="bg-card text-card-foreground rounded-lg shadow border-2 border-border overflow-hidden">
								<div className="relative aspect-[2/3]">
									<Image
										src={getPosterUrl(movie.poster_path)}
										alt={movie.title}
										className="w-full h-full object-cover"
										width={500}
										height={750}
									/>
									{movie.monitored && (
										<div className="absolute top-4 right-4 bg-primary text-primary-foreground p-2 rounded-lg shadow-lg">
											<Eye className="w-5 h-5" />
										</div>
									)}
								</div>
								<div className="p-6 space-y-4">
									<div>
										<h2 className="text-2xl font-bold mb-1">
											{movie.title}
										</h2>
										{movie.original_title &&
											movie.original_title !==
												movie.title && (
												<p className="text-sm text-muted-foreground italic mb-2">
													{movie.original_title}
												</p>
											)}
										{director && (
											<p className="text-sm text-muted-foreground">
												Directed by{" "}
												<span className="text-foreground font-medium">
													{director.name}
												</span>
											</p>
										)}
									</div>

									{/* Genres link to the filtered library, themes follow below */}
									<GenreChips
										library="movies"
										genres={genres}
										keywords={movie.keywords}
									/>

									{/* Movie Details. Tiles share the row and wrap to a new one when a label would not fit on one line. */}
									<div className="flex flex-wrap gap-2">
										<div className="flex-1 rounded-lg bg-muted/50 p-3 space-y-1">
											<span className="flex items-center gap-1.5 text-xs text-muted-foreground whitespace-nowrap">
												<Calendar className="w-3.5 h-3.5" />
												Release Date
											</span>
											<p className="text-sm font-medium">
												{movie.release_date
													? new Date(
															movie.release_date,
														).toLocaleDateString()
													: "Unknown"}
											</p>
										</div>
										<div className="flex-1 rounded-lg bg-muted/50 p-3 space-y-1">
											<span className="flex items-center gap-1.5 text-xs text-muted-foreground whitespace-nowrap">
												<Clock className="w-3.5 h-3.5" />
												Runtime
											</span>
											<p className="text-sm font-medium">
												{formatRuntime(movie.runtime)}
											</p>
										</div>
										<div className="flex-1 rounded-lg bg-muted/50 p-3 space-y-1">
											<span className="flex items-center gap-1.5 text-xs text-muted-foreground whitespace-nowrap">
												<Star className="w-3.5 h-3.5" />
												Rating
											</span>
											<p className="text-sm font-medium">
												{movie.rating > 0
													? `${movie.rating.toFixed(1)} / 10`
													: "N/A"}
											</p>
											{movie.vote_count > 0 && (
												<p className="text-xs text-muted-foreground">
													{movie.vote_count.toLocaleString()}{" "}
													votes
												</p>
											)}
										</div>
									</div>
								</div>
							</div>

							{/* Status & Monitoring */}
							<div className="bg-card text-card-foreground rounded-lg shadow border-2 border-border px-6 py-2 divide-y divide-border">
								<div className="flex justify-between items-center py-3">
									<span className="text-sm text-muted-foreground">
										Status
									</span>
									{
										<MediaStatusBadge
											status={movie.status}
											hasFile={movie.has_file}
											size="large"
										/>
									}
								</div>
								<div className="flex justify-between items-center py-3">
									<span className="text-sm text-muted-foreground">
										Monitoring
									</span>
									<MonitoringOptionsDropdown
										mediaType="movie"
										mediaId={movie.id}
										section="monitoring"
										currentState={{
											monitored: movie.monitored,
											upgradeAllowed:
												movie.upgrade_allowed,
										}}
										onUpdate={handleMonitoringUpdate}
									/>
								</div>
								<div className="flex justify-between items-center py-3">
									<span className="text-sm text-muted-foreground">
										Quality Upgrades
									</span>
									<MonitoringOptionsDropdown
										mediaType="movie"
										mediaId={movie.id}
										section="upgrades"
										currentState={{
											monitored: movie.monitored,
											upgradeAllowed:
												movie.upgrade_allowed,
										}}
										onUpdate={handleMonitoringUpdate}
									/>
								</div>
							</div>
						</div>

						{/* Right Column - Details. Panels flow into as many columns as the width allows. */}
						<div
							className={DETAIL_PANELS_CLASS}
							ref={arrangeDetailPanels}
						>
							{/* Overview */}
							{movie.overview && (
								<div
									className="bg-card text-card-foreground rounded-lg shadow border-2 border-border p-6"
									style={fullRowStyle}
								>
									<h3 className="text-lg font-bold mb-3 flex items-center gap-2">
										<Film className="w-5 h-5" />
										Overview
									</h3>
									<p className="text-muted-foreground leading-relaxed max-w-5xl">
										{movie.overview}
									</p>
								</div>
							)}

							{/* Action Buttons */}
							<div className="bg-card text-card-foreground rounded-lg shadow border-2 border-border p-6 space-y-3">
								<h4 className="text-sm text-muted-foreground">
									Actions
								</h4>
								<MoviePlayActions
									movieId={movie.id}
									hasFile={movie.has_file}
									title={movie.title}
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
										movie.status === "downloading"
									}
									className="w-full flex items-center justify-center gap-2 px-4 py-3 bg-green-600 text-white rounded-lg hover:bg-green-700 cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed transition font-medium"
								>
									<Download className="w-5 h-5" />
									{searchDownloadMutation.isPending
										? "Searching..."
										: "Auto Search & Download"}
								</button>

								<div className="flex flex-wrap gap-2">
									{canManageMedia("movies") && (
										<button
											onClick={() =>
												setShowManualImport(true)
											}
											className="flex-1 whitespace-nowrap flex flex-col items-center justify-center gap-1.5 px-2 py-3 bg-card text-foreground border-2 border-border rounded-lg hover:bg-accent transition text-sm font-medium cursor-pointer"
										>
											<Upload className="w-5 h-5" />
											Manual Import
										</button>
									)}
									{canManageMedia("movies") && (
										<button
											onClick={() =>
												setShowFixMatch(true)
											}
											className="flex-1 whitespace-nowrap flex flex-col items-center justify-center gap-1.5 px-2 py-3 bg-card text-foreground border-2 border-border rounded-lg hover:bg-accent transition text-sm font-medium cursor-pointer"
											title="Match to another title"
										>
											<FileSearch className="w-5 h-5" />
											Fix match
										</button>
									)}
									<button
										onClick={() =>
											refreshMetadataMutation.mutate()
										}
										disabled={
											refreshMetadataMutation.isPending
										}
										className="flex-1 whitespace-nowrap flex flex-col items-center justify-center gap-1.5 px-2 py-3 bg-card text-foreground border-2 border-border rounded-lg hover:bg-accent transition text-sm font-medium cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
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
										disabled={rescanFilesMutation.isPending}
										className="flex-1 whitespace-nowrap flex flex-col items-center justify-center gap-1.5 px-2 py-3 bg-card text-foreground border-2 border-border rounded-lg hover:bg-accent transition text-sm font-medium cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
										title="Rescan files on disk"
									>
										<ScanLine
											className={`w-5 h-5 ${rescanFilesMutation.isPending ? "animate-spin" : ""}`}
										/>
										Rescan
									</button>
									<MediaAnalysisButton
										mediaType="movie"
										mediaId={movie.id}
										title={movie.title}
										className="flex-1 whitespace-nowrap flex flex-col items-center justify-center gap-1.5 px-2 py-3 bg-card text-foreground border-2 border-border rounded-lg hover:bg-accent transition text-sm font-medium cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
									/>
								</div>

								<div className="pt-3 border-t border-border">
									<button
										onClick={() => setShowDeleteModal(true)}
										className="w-full flex items-center justify-center gap-2 px-4 py-2.5 border-2 border-destructive/50 text-destructive rounded-lg hover:bg-destructive/10 transition font-medium cursor-pointer"
									>
										<Trash2 className="w-4 h-4" />
										Delete Movie
									</button>
								</div>
							</div>

							{/* Collection & External Links */}
							{(movie.collection_name ||
								movie.tmdb_id ||
								movie.imdb_id) && (
								<div className="bg-card text-card-foreground rounded-lg shadow border-2 border-border p-6 space-y-4">
									{movie.collection_name && (
										<div>
											<h4 className="text-sm font-medium text-muted-foreground mb-2">
												Collection
											</h4>
											<div className="flex items-center gap-2 px-3 py-2 bg-muted rounded-lg">
												<Folder className="w-4 h-4 text-primary" />
												<span className="text-sm font-medium">
													{movie.collection_name}
												</span>
											</div>
										</div>
									)}

									{(movie.tmdb_id || movie.imdb_id) && (
										<div>
											<h4 className="text-sm font-medium text-muted-foreground mb-2">
												External Links
											</h4>
											<div className="space-y-2">
												{movie.tmdb_id && (
													<a
														href={`https://www.themoviedb.org/movie/${movie.tmdb_id}`}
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
												{movie.imdb_id && (
													<a
														href={`https://www.imdb.com/title/${movie.imdb_id}`}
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
											</div>
										</div>
									)}
								</div>
							)}

							{/* File Quality Info */}
							{movie.has_file && (
								<FileQualityInfo
									mediaType="movie"
									mediaId={movie.id}
									files={files?.files || []}
									downloadMode={files?.download_mode}
									qualityCutoff={files?.quality_cutoff}
								/>
							)}

							{/* Download History */}
							<DownloadHistoryPanel
								mediaType="movie"
								mediaId={movie.id}
							/>

							{/* Cast & Crew */}
							{credits &&
								(credits.cast?.length > 0 ||
									credits.crew?.length > 0) && (
									<div style={fullRowStyle}>
										<CastCrewSection
											mediaType="movie"
											cast={credits.cast || []}
											crew={credits.crew || []}
											layout="grid"
										/>
									</div>
								)}

							{/* Better releases mesh members have */}
							<MeshHintsPanel
								mediaType="movie"
								mediaId={movie.id}
								onSearch={(query) => {
									setHintQuery(query);
									setShowInteractiveSearch(true);
								}}
							/>

							{/* Soundtrack albums in the music library */}
							<SoundtrackRow
								mediaType="movie"
								mediaId={movie.id}
							/>

							{/* Tags & Production Companies */}
							<TagsEditor mediaType="movie" mediaId={movie.id} />

							{movie.production_companies &&
								Array.isArray(movie.production_companies) &&
								movie.production_companies.length > 0 && (
									<div className="bg-card text-card-foreground rounded-lg shadow border-2 border-border p-6">
										<h3 className="text-lg font-bold mb-4">
											Production Companies
										</h3>
										<div className="flex flex-wrap gap-4">
											{movie.production_companies.map(
												(company: any) => (
													<div
														key={
															company.id ||
															company.name
														}
														className="flex items-center gap-2 px-3 py-2 bg-muted rounded-lg"
													>
														{company.logo_path ? (
															// eslint-disable-next-line @next/next/no-img-element -- Studio logo sized with w-auto has no fixed aspect for next/image to reserve space with.
															<img
																src={getPosterUrl(
																	company.logo_path,
																	"w92",
																)}
																alt={
																	company.name
																}
																className="h-6 w-auto object-contain"
															/>
														) : null}
														<span className="text-sm font-medium">
															{company.name}
														</span>
													</div>
												),
											)}
										</div>
									</div>
								)}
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
				title={movie.title}
				hasFiles={movie.has_file}
			/>

			<InteractiveSearchModal
				key={hintQuery ?? "item"}
				isOpen={showInteractiveSearch}
				onClose={() => {
					setShowInteractiveSearch(false);
					setHintQuery(null);
				}}
				mediaType="movie"
				mediaId={movie.id}
				mediaTitle={movie.title}
				mediaPoster={movie.poster_path}
				searchQuery={
					hintQuery ??
					`${movie.title} ${movie.release_date ? new Date(movie.release_date).getFullYear() : ""}`
				}
			/>

			{showFixMatch && (
				<FixMatchModal
					mediaType="movie"
					mediaId={movie.id}
					mediaTitle={movie.title}
					onClose={() => setShowFixMatch(false)}
				/>
			)}

			<ManualImportModal
				isOpen={showManualImport}
				onClose={() => setShowManualImport(false)}
				mediaType="movie"
				mediaId={movie.id}
				mediaTitle={movie.title}
				onImportComplete={() => {
					invalidateMediaItem(queryClient, "movie", movieId);
					queryClient.invalidateQueries({
						queryKey: ["files", "movie", movieId],
					});
				}}
			/>
		</div>
	);
}
