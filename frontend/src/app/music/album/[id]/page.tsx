"use client";

import Image from "next/image";
import { usePermissions } from "@/contexts/PermissionContext";
import { useState } from "react";
import { useParams, useRouter } from "next/navigation";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import PageHeader from "@/components/PageHeader";
import { isMissing, LoadError } from "@/components/ListState";
import {
	DETAIL_LAYOUT_CLASS,
	DETAIL_PANELS_CLASS,
	fullRowStyle,
	pageWidthClass,
} from "@/lib/pageLayout";
import { arrangeDetailPanels } from "@/lib/detailPanels";
import DeleteConfirmModal from "@/components/DeleteConfirmModal";
import InteractiveSearchModal from "@/components/InteractiveSearchModal";
import ManualImportModal from "@/components/ManualImportModal";
import MonitoringOptionsDropdown from "@/components/MonitoringOptionsDropdown";
import DownloadHistoryPanel from "@/components/DownloadHistoryPanel";
import FileQualityInfo from "@/components/FileQualityInfo";
import TagsEditor from "@/components/TagsEditor";
import {
	Play,
	Pause,
	Download,
	Music2,
	Clock,
	Disc3,
	ArrowLeft,
	Eye,
	EyeOff,
	Trash2,
	RefreshCw,
	Search,
	ExternalLink,
	Upload,
	User,
	Volume2,
} from "lucide-react";
import Link from "next/link";
import GenreChips from "@/components/GenreChips";
import { useListening } from "@/components/music/Listening";
import {
	ListeningPanel,
	TrackRowListening,
} from "@/components/music/ItemListening";
import { SoundtrackFor } from "@/components/music/Soundtracks";
import DeviceDownloadButton from "@/components/offline/DeviceDownloadButton";
import { formatClock, formatRuntime } from "@/lib/format";
import { MediaStatusBadge } from "@/components/StatusBadge";
import {
	useMusicPlayer,
	type MusicTrack,
} from "@/components/player/MusicPlayerContext";
import { usePreviewAudio } from "@/components/player/usePreviewAudio";

interface Album {
	id: number;
	title: string;
	cover: string | null;
	cover_medium: string | null;
	cover_big: string | null;
	cover_xl: string | null;
	release_date: string;
	deezer_id: number;
	artist_id: number;
	artist_name: string;
	nb_tracks: number;
	duration: number;
	status: string;
	monitored: boolean;
	upgrade_allowed: boolean | null;
	has_file: boolean;
	file_path: string | null;
	file_size: number | null;
	record_type: string | null;
	upc: string | null;
	explicit_lyrics: boolean | null;
	genres?: { id?: number; name: string }[] | null;
}

interface Track {
	id: number;
	title: string;
	duration: number;
	track_position: number;
	disk_number: number;
	preview: string | null;
	has_file: boolean;
	explicit_lyrics: boolean;
	artist_name: string;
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

export default function AlbumDetailPage() {
	const params = useParams();
	const router = useRouter();
	const albumId = parseInt(params.id as string);
	const queryClient = useQueryClient();

	const [showDeleteModal, setShowDeleteModal] = useState(false);
	const [showInteractiveSearch, setShowInteractiveSearch] = useState(false);
	const [showManualImport, setShowManualImport] = useState(false);
	const { canManage: canManageMedia, hasPermission } = usePermissions();
	const canPlayMusic = hasPermission("music.play");
	const musicPlayer = useMusicPlayer();
	const preview = usePreviewAudio();
	const currentlyPlaying = preview.playingId;
	const { volume, currentTime, duration } = preview;

	const {
		data: album,
		isLoading: albumLoading,
		error: albumError,
		refetch: refetchAlbum,
		isFetching: albumFetching,
	} = useQuery({
		queryKey: ["album", albumId],
		queryFn: async () => {
			const response = await api.get(`/music/albums/${albumId}`);
			return response.data as Album;
		},
	});

	const { data: tracks, isLoading: tracksLoading } = useQuery({
		queryKey: ["tracks", albumId],
		queryFn: async () => {
			// The album tracks route returns every track of the album in one response.
			const response = await api.get(`/music/albums/${albumId}/tracks`);
			return response.data as Track[];
		},
	});

	// The profile's like and plays of each track, read in one request.
	const listening = useListening(
		tracks?.map((track) => track.id) ?? [],
		[],
		canPlayMusic,
	);

	const { data: files } = useQuery({
		queryKey: ["files", "album", albumId],
		queryFn: async () => {
			const response = await api.get(`/files/album/${albumId}`);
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
		enabled: !!album?.has_file,
	});

	const addTracksMutation = useMutation({
		meta: {
			successMessage: "Tracks added",
			errorTitle: "Couldn't add the tracks",
		},
		mutationFn: async () => {
			const response = await api.post(
				`/music/albums/${albumId}/add-tracks`,
			);
			return response.data;
		},
		onSuccess: () => {
			queryClient.invalidateQueries({ queryKey: ["tracks", albumId] });
			queryClient.invalidateQueries({ queryKey: ["album", albumId] });
		},
	});

	const searchDownloadMutation = useMutation({
		meta: {
			successMessage:
				"Search started. A download begins when a release is found.",
			errorTitle: "Couldn't start the search",
		},
		mutationFn: async () => {
			const response = await api.post(
				`/music/albums/${albumId}/search-download`,
			);
			return response.data;
		},
		onSuccess: () => {
			queryClient.invalidateQueries({ queryKey: ["album", albumId] });
		},
	});

	const toggleMonitoredMutation = useMutation({
		meta: {
			errorTitle: "Couldn't change monitoring",
		},
		mutationFn: async (monitored: boolean) => {
			const response = await api.put(`/music/albums/${albumId}`, {
				monitored,
			});
			return response.data;
		},
		onSuccess: () => {
			queryClient.invalidateQueries({ queryKey: ["album", albumId] });
		},
	});

	const refreshMetadataMutation = useMutation({
		meta: {
			successMessage: "Metadata refreshed",
			errorTitle: "Couldn't refresh the metadata",
		},
		mutationFn: async () => {
			const response = await api.post(
				`/music/albums/${albumId}/refresh-metadata`,
			);
			return response.data;
		},
		onSuccess: () => {
			queryClient.invalidateQueries({ queryKey: ["album", albumId] });
		},
	});

	const deleteAlbumMutation = useMutation({
		meta: {
			successMessage: "Removed from your library",
			errorTitle: "Couldn't remove the album",
		},
		mutationFn: async (deleteFiles: boolean) => {
			const response = await api.delete(
				`/music/albums/${albumId}/delete?delete_files=${deleteFiles}`,
			);
			return response.data;
		},
		onSuccess: () => {
			queryClient.invalidateQueries({ queryKey: ["albums"] });
			queryClient.invalidateQueries({ queryKey: ["tracks"] });
			queryClient.invalidateQueries({ queryKey: ["artists"] });
			if (album?.artist_id) {
				const artistKey = String(album.artist_id);
				queryClient.invalidateQueries({
					queryKey: ["artist", artistKey],
				});
				queryClient.invalidateQueries({
					queryKey: ["discography", artistKey],
				});
			}
			if (album?.artist_id) {
				router.push(`/music/artist/${album.artist_id}`);
			} else {
				router.push("/music");
			}
		},
	});

	const getCoverUrl = (album: Album) => {
		return (
			album.cover_xl ||
			album.cover_big ||
			album.cover_medium ||
			album.cover ||
			"/placeholder-poster.svg"
		);
	};

	const getTrackNumber = (track: Track) => {
		if (!track.track_position) return "-";
		const hasMultipleDiscs =
			tracks && tracks.some((t) => t.disk_number > 1);
		if (hasMultipleDiscs) {
			return `${track.disk_number || 1}-${track.track_position}`;
		}
		return track.track_position.toString();
	};

	const handlePlayPreview = (track: Track) => {
		if (!track.preview) return;
		void preview.toggle(track.id, track.preview);
	};

	const handleVolumeChange = preview.setVolume;

	// Queues the album's downloaded tracks in the music bar, starting at the chosen one.
	const handlePlayTrack = (track: Track) => {
		if (!album || !tracks) return;
		if (musicPlayer.current?.id === track.id) {
			musicPlayer.toggle();
			return;
		}
		const owned = tracks.filter((item) => item.has_file);
		const queue: MusicTrack[] = owned.map((item) => ({
			id: item.id,
			title: item.title,
			artist: item.artist_name || album.artist_name,
			album: album.title,
			artworkUrl:
				album.cover_xl ||
				album.cover_big ||
				album.cover_medium ||
				album.cover,
			duration: item.duration,
			albumId: album.id,
			artistId: album.artist_id || null,
		}));
		preview.stop();
		musicPlayer.playQueue(
			queue,
			Math.max(
				owned.findIndex((item) => item.id === track.id),
				0,
			),
		);
	};

	const ownedTracks = tracks?.filter((track) => track.has_file) ?? [];

	const handleDeleteConfirm = (deleteFiles: boolean) => {
		setShowDeleteModal(false);
		deleteAlbumMutation.mutate(deleteFiles);
	};

	const handleMonitoringUpdate = () => {
		queryClient.invalidateQueries({ queryKey: ["album", albumId] });
	};

	if (albumLoading) {
		return (
			<div className="min-h-screen">
				<PageHeader
					title="Loading..."
					description="Loading album details"
					gradientFrom="purple-600/10"
					gradientVia="pink-600/10"
					gradientTo="rose-600/10"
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

	if (!album) {
		const loadFailed = albumError !== null && !isMissing(albumError);
		return (
			<div className="min-h-screen">
				<PageHeader
					title={loadFailed ? "Album" : "Not Found"}
					description={
						loadFailed
							? "The album could not be loaded"
							: "Album not found"
					}
					gradientFrom="purple-600/10"
					gradientVia="pink-600/10"
					gradientTo="rose-600/10"
					width="wide"
				/>
				<div className={`${pageWidthClass("wide")} py-8`}>
					{loadFailed ? (
						<LoadError
							what="this album"
							error={albumError}
							onRetry={() => refetchAlbum()}
							isRetrying={albumFetching}
						/>
					) : (
						<div className="text-center py-12">
							<p className="text-muted-foreground mb-4">
								Album not found
							</p>
							<Link
								href="/music"
								className="inline-flex items-center gap-2 px-6 py-3 bg-primary text-primary-foreground rounded-lg hover:opacity-90 transition font-medium"
							>
								<ArrowLeft className="w-5 h-5" />
								Back to Music
							</Link>
						</div>
					)}
				</div>
			</div>
		);
	}

	const backLink = album.artist_id
		? `/music/artist/${album.artist_id}`
		: "/music";
	const backText = album.artist_id
		? `Back to ${album.artist_name}`
		: "Back to Music";

	return (
		<div className="min-h-screen">
			<PageHeader
				title={album.title}
				description={`by ${album.artist_name}`}
				gradientFrom="purple-600/10"
				gradientVia="pink-600/10"
				gradientTo="rose-600/10"
				width="wide"
			>
				<Link
					href={backLink}
					className="flex items-center gap-2 px-4 py-2 bg-card text-foreground border-2 border-border rounded-lg hover:bg-accent transition font-medium"
				>
					<ArrowLeft className="w-4 h-4" />
					{backText}
				</Link>
			</PageHeader>

			<div className={`${pageWidthClass("wide")} py-8`}>
				<div className={DETAIL_LAYOUT_CLASS}>
					{/* Album Info Card */}
					<div className="space-y-6">
						<div className="bg-card text-card-foreground rounded-lg shadow border-2 border-border overflow-hidden sticky top-8">
							<div className="relative aspect-square">
								<Image
									src={getCoverUrl(album)}
									alt={album.title}
									className="w-full h-full object-cover"
									width={500}
									height={500}
								/>
								{album.monitored && (
									<div className="absolute top-4 right-4 bg-primary text-primary-foreground p-2 rounded-lg shadow-lg">
										<Eye className="w-5 h-5" />
									</div>
								)}
							</div>
							<div className="p-6 space-y-4">
								<div>
									<div className="flex items-center gap-2 mb-2">
										<h2 className="text-2xl font-bold">
											{album.title}
										</h2>
										{album.explicit_lyrics && (
											<span className="px-2 py-0.5 text-xs rounded bg-red-500/20 text-red-400 border border-red-500/50 font-bold">
												EXPLICIT
											</span>
										)}
									</div>
									{album.artist_id ? (
										<Link
											href={`/music/artist/${album.artist_id}`}
											className="flex items-center gap-2 text-primary hover:underline font-medium"
										>
											<User className="w-4 h-4" />
											{album.artist_name}
										</Link>
									) : (
										<p className="flex items-center gap-2 text-muted-foreground">
											<User className="w-4 h-4" />
											{album.artist_name}
										</p>
									)}
								</div>

								<GenreChips
									library="music"
									view="albums"
									genres={album.genres}
								/>

								<ListeningPanel
									kind="album"
									id={album.id}
									title={album.title}
									artistId={album.artist_id}
								/>

								<div className="space-y-2 text-sm">
									<div className="flex justify-between">
										<span className="text-muted-foreground">
											Release Date:
										</span>
										<span className="font-medium">
											{album.release_date
												? new Date(
														album.release_date,
													).toLocaleDateString()
												: "Unknown"}
										</span>
									</div>
									<div className="flex justify-between">
										<span className="text-muted-foreground">
											Tracks:
										</span>
										<span className="font-medium">
											{album.nb_tracks || 0}
										</span>
									</div>
									<div className="flex justify-between">
										<span className="text-muted-foreground">
											Duration:
										</span>
										<span className="font-medium">
											{formatRuntime(album.duration / 60)}
										</span>
									</div>
									{album.record_type && (
										<div className="flex justify-between">
											<span className="text-muted-foreground">
												Type:
											</span>
											<span className="font-medium capitalize">
												{album.record_type}
											</span>
										</div>
									)}
									{album.upc && (
										<div className="flex justify-between">
											<span className="text-muted-foreground">
												UPC:
											</span>
											<span className="font-mono text-xs">
												{album.upc}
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
												status={album.status}
												hasFile={album.has_file}
												size="large"
											/>
										}
									</div>
									<div className="flex justify-between items-center gap-3">
										<span className="text-sm text-muted-foreground">
											Monitoring
										</span>
										<MonitoringOptionsDropdown
											mediaType="album"
											mediaId={album.id}
											section="monitoring"
											currentState={{
												monitored: album.monitored,
												upgradeAllowed:
													album.upgrade_allowed,
											}}
											onUpdate={handleMonitoringUpdate}
										/>
									</div>
									<div className="flex justify-between items-center gap-3">
										<span className="text-sm text-muted-foreground">
											Quality Upgrades
										</span>
										<MonitoringOptionsDropdown
											mediaType="album"
											mediaId={album.id}
											section="upgrades"
											currentState={{
												monitored: album.monitored,
												upgradeAllowed:
													album.upgrade_allowed,
											}}
											onUpdate={handleMonitoringUpdate}
										/>
									</div>
								</div>

								<div className="space-y-2">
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
											album.status === "downloading"
										}
										className="w-full flex items-center justify-center gap-2 px-4 py-3 bg-green-600 text-white rounded-lg hover:bg-green-700 disabled:opacity-50 disabled:cursor-not-allowed transition font-medium cursor-pointer"
									>
										<Download className="w-5 h-5" />
										{searchDownloadMutation.isPending
											? "Searching..."
											: "Auto Search & Download"}
									</button>

									{canManageMedia("music") && (
										<button
											onClick={() =>
												setShowManualImport(true)
											}
											className="w-full flex items-center justify-center gap-2 px-4 py-3 bg-card text-foreground border-2 border-border rounded-lg hover:bg-accent transition font-medium cursor-pointer"
										>
											<Upload className="w-5 h-5" />
											Manual Import
										</button>
									)}

									<div className="flex gap-2">
										<button
											onClick={() =>
												refreshMetadataMutation.mutate()
											}
											disabled={
												refreshMetadataMutation.isPending
											}
											className="flex-1 flex items-center justify-center gap-2 px-4 py-3 bg-card text-foreground border-2 border-border rounded-lg hover:bg-accent transition font-medium disabled:opacity-50 cursor-pointer disabled:cursor-not-allowed"
										>
											<RefreshCw
												className={`w-5 h-5 ${refreshMetadataMutation.isPending ? "animate-spin" : ""}`}
											/>
											Refresh
										</button>
										<button
											onClick={() =>
												setShowDeleteModal(true)
											}
											className="flex items-center justify-center gap-2 px-4 py-3 bg-destructive text-destructive-foreground rounded-lg hover:opacity-90 transition font-medium cursor-pointer"
										>
											<Trash2 className="w-5 h-5" />
										</button>
									</div>
								</div>

								{/* External Links */}
								{album.deezer_id && (
									<div className="pt-4 border-t border-border">
										<h4 className="text-sm font-medium text-muted-foreground mb-2">
											External Links
										</h4>
										<a
											href={`https://www.deezer.com/album/${album.deezer_id}`}
											target="_blank"
											rel="noopener noreferrer"
											className="flex items-center gap-2 px-3 py-2 bg-muted hover:bg-muted/80 rounded-lg transition text-sm cursor-pointer"
										>
											{/* eslint-disable-next-line @next/next/no-img-element --
											     Third party brand icon at a fixed 16px from a host that is not in
											     images.remotePatterns. Optimizing it would add a request for no gain. */}
											<img
												src="https://www.deezer.com/favicon.ico"
												alt="Deezer"
												className="w-4 h-4"
											/>
											View on Deezer
											<ExternalLink className="w-3 h-3 text-muted-foreground ml-auto" />
										</a>
									</div>
								)}
							</div>
						</div>
					</div>

					{/* Right Column - Tracks & Info. Panels flow into as many columns as the width allows. */}
					<div
						className={DETAIL_PANELS_CLASS}
						ref={arrangeDetailPanels}
					>
						{/* File Quality Info */}
						{album.has_file && (
							<FileQualityInfo
								mediaType="album"
								mediaId={album.id}
								files={files?.files || []}
								downloadMode={files?.download_mode}
								qualityCutoff={files?.quality_cutoff}
							/>
						)}

						{/* Tags */}
						<TagsEditor mediaType="album" mediaId={album.id} />

						{/* Download History */}
						<DownloadHistoryPanel
							mediaType="album"
							mediaId={album.id}
						/>

						{/* Movies and shows this album is the soundtrack of */}
						<SoundtrackFor albumId={album.id} />

						{/* Tracks Listing */}
						<div
							className="bg-card text-card-foreground rounded-lg shadow border-2 border-border overflow-hidden"
							style={fullRowStyle}
						>
							<div className="p-6 border-b border-border">
								<div className="flex justify-between items-center">
									<h3 className="text-xl font-bold flex items-center gap-2">
										<Music2 className="w-6 h-6" />
										Track Listing
									</h3>
									{canPlayMusic && ownedTracks.length > 0 && (
										<div className="flex items-center gap-2">
											<DeviceDownloadButton
												variant="icon"
												target={{
													kind: "album",
													albumId: album.id,
												}}
												title={album.title}
											/>
											<button
												onClick={() =>
													handlePlayTrack(
														ownedTracks[0],
													)
												}
												className="flex items-center gap-2 px-4 py-2 bg-primary text-primary-foreground rounded-lg hover:opacity-90 transition font-medium cursor-pointer"
											>
												<Play className="w-4 h-4" />
												Play album
											</button>
										</div>
									)}
									{tracks && tracks.length === 0 && (
										<button
											onClick={() =>
												addTracksMutation.mutate()
											}
											disabled={
												addTracksMutation.isPending
											}
											className="flex items-center gap-2 px-4 py-2 bg-primary text-primary-foreground rounded-lg hover:opacity-90 disabled:opacity-50 disabled:cursor-not-allowed transition font-medium cursor-pointer"
										>
											<Download className="w-4 h-4" />
											{addTracksMutation.isPending
												? "Fetching..."
												: "Fetch Tracks from Deezer"}
										</button>
									)}
								</div>
							</div>

							{tracksLoading ? (
								<div className="p-12 text-center">
									<div className="w-8 h-8 border-2 border-primary border-t-transparent rounded-full animate-spin mx-auto" />
								</div>
							) : !tracks || tracks.length === 0 ? (
								<div className="p-12 text-center">
									<Music2 className="w-16 h-16 mx-auto mb-4 text-muted-foreground opacity-50" />
									<p className="text-muted-foreground mb-4">
										No tracks found for this album.
									</p>
									<button
										onClick={() =>
											addTracksMutation.mutate()
										}
										disabled={addTracksMutation.isPending}
										className="inline-flex items-center gap-2 px-6 py-3 bg-primary text-primary-foreground rounded-lg hover:opacity-90 disabled:opacity-50 disabled:cursor-not-allowed transition font-medium cursor-pointer"
									>
										<Download className="w-5 h-5" />
										{addTracksMutation.isPending
											? "Fetching from Deezer..."
											: "Fetch Tracks from Deezer"}
									</button>
								</div>
							) : (
								<div className="overflow-x-auto">
									<table className="w-full">
										<thead className="bg-accent/50">
											<tr>
												<th className="px-6 py-3 text-left text-xs font-medium text-muted-foreground uppercase tracking-wider">
													#
												</th>
												<th className="px-6 py-3 text-left text-xs font-medium text-muted-foreground uppercase tracking-wider">
													Title
												</th>
												<th className="px-6 py-3 text-center text-xs font-medium text-muted-foreground uppercase tracking-wider">
													<Clock className="w-4 h-4 inline" />
												</th>
												{canPlayMusic && (
													<th className="px-6 py-3 text-center text-xs font-medium text-muted-foreground uppercase tracking-wider">
														Play
													</th>
												)}
												{canPlayMusic && (
													<th className="px-6 py-3 text-center text-xs font-medium text-muted-foreground uppercase tracking-wider">
														Yours
													</th>
												)}
												<th className="px-6 py-3 text-center text-xs font-medium text-muted-foreground uppercase tracking-wider">
													Preview
												</th>
												<th className="px-6 py-3 text-center text-xs font-medium text-muted-foreground uppercase tracking-wider">
													Status
												</th>
											</tr>
										</thead>
										<tbody className="divide-y divide-border">
											{tracks.map((track) => (
												<tr
													key={track.id}
													className="hover:bg-accent/30 transition"
												>
													<td className="px-6 py-4 whitespace-nowrap text-sm text-muted-foreground font-mono">
														{getTrackNumber(track)}
													</td>
													<td className="px-6 py-4">
														<div className="flex items-center gap-2">
															{track.explicit_lyrics && (
																<span className="px-1.5 py-0.5 text-xs rounded bg-red-500/20 text-red-400 border border-red-500/50 font-bold">
																	E
																</span>
															)}
															<span className="font-medium">
																{track.title}
															</span>
														</div>
														{track.artist_name &&
															track.artist_name !==
																album.artist_name && (
																<div className="text-xs text-muted-foreground mt-1">
																	{
																		track.artist_name
																	}
																</div>
															)}
													</td>
													<td className="px-6 py-4 whitespace-nowrap text-sm text-center font-mono">
														{formatClock(
															track.duration,
															"--:--",
														)}
													</td>
													{canPlayMusic && (
														<td className="px-6 py-4 whitespace-nowrap text-center">
															{track.has_file ? (
																<button
																	onClick={() =>
																		handlePlayTrack(
																			track,
																		)
																	}
																	className={`p-2 rounded-full transition cursor-pointer ${
																		musicPlayer
																			.current
																			?.id ===
																			track.id &&
																		musicPlayer.playing
																			? "bg-primary text-primary-foreground"
																			: "bg-primary/20 text-primary hover:bg-primary hover:text-primary-foreground"
																	}`}
																	title={
																		musicPlayer
																			.current
																			?.id ===
																			track.id &&
																		musicPlayer.playing
																			? "Pause"
																			: "Play track"
																	}
																	aria-label={`Play ${track.title}`}
																>
																	{musicPlayer
																		.current
																		?.id ===
																		track.id &&
																	musicPlayer.playing ? (
																		<Pause className="w-4 h-4" />
																	) : (
																		<Play className="w-4 h-4" />
																	)}
																</button>
															) : (
																<span className="text-xs text-muted-foreground">
																	-
																</span>
															)}
														</td>
													)}
													{canPlayMusic && (
														<td className="px-2 py-4 whitespace-nowrap text-center">
															<TrackRowListening
																trackId={
																	track.id
																}
																title={
																	track.title
																}
																albumId={
																	album.id
																}
																artistId={
																	album.artist_id
																}
																state={
																	listening
																		.tracks[
																		String(
																			track.id,
																		)
																	]
																}
															/>
														</td>
													)}
													<td className="px-6 py-4 whitespace-nowrap text-center">
														{track.preview ? (
															<button
																onClick={() =>
																	handlePlayPreview(
																		track,
																	)
																}
																className={`p-2 rounded-full transition cursor-pointer ${
																	currentlyPlaying ===
																	track.id
																		? "bg-primary text-primary-foreground"
																		: "bg-accent hover:bg-primary hover:text-primary-foreground"
																}`}
																title={
																	currentlyPlaying ===
																	track.id
																		? "Pause preview"
																		: "Play 30s preview"
																}
															>
																{currentlyPlaying ===
																track.id ? (
																	<Pause className="w-4 h-4" />
																) : (
																	<Play className="w-4 h-4" />
																)}
															</button>
														) : (
															<span className="text-xs text-muted-foreground">
																N/A
															</span>
														)}
													</td>
													<td className="px-6 py-4 whitespace-nowrap text-center">
														{track.has_file ? (
															<span className="inline-flex items-center gap-1 px-2 py-1 text-xs rounded bg-green-500/20 text-green-400 border border-green-500/50 font-medium">
																<Download className="w-3 h-3" />
																Downloaded
															</span>
														) : (
															<span className="text-xs text-muted-foreground">
																-
															</span>
														)}
													</td>
												</tr>
											))}
										</tbody>
									</table>
								</div>
							)}

							{tracks && tracks.length > 0 && (
								<div className="px-6 py-4 bg-accent/30 border-t border-border space-y-3">
									{/* Audio Progress - only shown when playing */}
									{currentlyPlaying && (
										<div className="flex items-center gap-2">
											<span className="text-xs text-muted-foreground font-mono w-10">
												{formatClock(currentTime)}
											</span>
											<div className="flex-1 h-1.5 bg-muted rounded-full overflow-hidden">
												<div
													className="h-full bg-primary transition-all duration-100"
													style={{
														width: `${duration > 0 ? (currentTime / duration) * 100 : 0}%`,
													}}
												/>
											</div>
											<span className="text-xs text-muted-foreground font-mono w-10 text-right">
												{formatClock(duration)}
											</span>
										</div>
									)}

									<div className="flex items-center justify-between text-sm">
										<div className="flex items-center gap-4">
											<span className="text-muted-foreground">
												<Disc3 className="w-4 h-4 inline mr-1" />
												{tracks.length} tracks
											</span>
											<span className="text-muted-foreground">
												<Clock className="w-4 h-4 inline mr-1" />
												{formatRuntime(
													tracks.reduce(
														(sum, t) =>
															sum +
															(t.duration || 0),
														0,
													) / 60,
												)}
											</span>
										</div>
										<div className="flex items-center gap-4">
											<div className="flex items-center gap-2">
												<Volume2 className="w-4 h-4 text-muted-foreground" />
												<input
													type="range"
													min="0"
													max="1"
													step="0.01"
													value={volume}
													onChange={(e) =>
														handleVolumeChange(
															parseFloat(
																e.target.value,
															),
														)
													}
													className="w-20 h-1.5 bg-muted rounded-full appearance-none cursor-pointer [&::-webkit-slider-thumb]:appearance-none [&::-webkit-slider-thumb]:w-3 [&::-webkit-slider-thumb]:h-3 [&::-webkit-slider-thumb]:bg-primary [&::-webkit-slider-thumb]:rounded-full [&::-webkit-slider-thumb]:cursor-pointer [&::-moz-range-thumb]:w-3 [&::-moz-range-thumb]:h-3 [&::-moz-range-thumb]:bg-primary [&::-moz-range-thumb]:rounded-full [&::-moz-range-thumb]:border-0 [&::-moz-range-thumb]:cursor-pointer"
													title={`Volume: ${Math.round(volume * 100)}%`}
												/>
											</div>
											<div className="text-muted-foreground">
												{
													tracks.filter(
														(t) => t.has_file,
													).length
												}{" "}
												/ {tracks.length} downloaded
											</div>
										</div>
									</div>
								</div>
							)}
						</div>
					</div>
				</div>
			</div>

			{/* Modals */}
			<DeleteConfirmModal
				isOpen={showDeleteModal}
				onCancel={() => setShowDeleteModal(false)}
				onConfirm={handleDeleteConfirm}
				title={album.title}
				hasFiles={album.has_file}
			/>

			<InteractiveSearchModal
				isOpen={showInteractiveSearch}
				onClose={() => setShowInteractiveSearch(false)}
				mediaType="album"
				mediaId={album.id}
				mediaTitle={album.title}
				mediaPoster={album.cover_xl}
				searchQuery={`${album.artist_name} ${album.title}`}
			/>

			<ManualImportModal
				isOpen={showManualImport}
				onClose={() => setShowManualImport(false)}
				mediaType="album"
				mediaId={album.id}
				mediaTitle={album.title}
				onImportComplete={() => {
					queryClient.invalidateQueries({
						queryKey: ["album", albumId],
					});
					queryClient.invalidateQueries({
						queryKey: ["files", "album", albumId],
					});
				}}
			/>
		</div>
	);
}
