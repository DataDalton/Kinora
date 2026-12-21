"use client";

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { Search, Plus, Music2, Upload, Check } from "lucide-react";
import Link from "next/link";
import Image from "next/image";
import PageHeader from "@/components/PageHeader";
import LibraryImportModal from "@/components/LibraryImportModal";
import { usePermissions } from "@/contexts/PermissionContext";
import BulkSelectionToolbar, {
	type BulkAction,
} from "@/components/BulkSelectionToolbar";
import { formatClock } from "@/lib/format";
import { pageWidthClass, posterGridStyle } from "@/lib/pageLayout";
import GenreFilter, { useGenreFilter } from "@/components/GenreFilter";
import { REPEATED_PARAMS } from "@/lib/genres";
import { useDebouncedSearch } from "@/hooks/useDebouncedSearch";
import { useAddressSearch } from "@/lib/useAddressSearch";
import { MusicNav } from "@/components/music/MusicNav";

interface Tag {
	id: number;
	name: string;
	color: string | null;
}

interface Artist {
	id: number;
	name: string;
	picture: string | null;
	picture_medium: string | null;
	picture_big: string | null;
	picture_xl: string | null;
	deezer_id: number;
	monitored: boolean;
	nb_album: number;
	nb_fan: number;
	has_files: boolean;
	tags?: Tag[];
}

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
	status: string;
	monitored: boolean;
	has_file: boolean;
	explicit_lyrics: boolean | null;
	tags?: Tag[];
}

interface Track {
	id: number;
	title: string;
	duration: number;
	track_position: number;
	disk_number: number;
	deezer_id: number;
	album_id: number;
	isrc: string | null;
	explicit_lyrics: boolean;
	preview: string | null;
	artist_name: string;
	album_title: string;
	album_cover: string | null;
	album_cover_medium: string | null;
	album_cover_big: string | null;
	album_cover_xl: string | null;
	has_file: boolean;
}

type MusicView = "artists" | "albums" | "tracks";

// One page of a music list endpoint. Each endpoint names its rows after itself.
interface MusicListPage {
	artists?: Artist[];
	albums?: Album[];
	tracks?: Track[];
	total: number;
	page: number;
	limit: number;
}

const PAGE_SIZE = 20;

// A track has no folder, tags or profile of its own, so these bulk actions do not apply.
const TRACK_HIDDEN_ACTIONS: BulkAction[] = [
	"rename",
	"add-tags",
	"remove-tags",
	"change-profile",
];

type MusicListParams = Record<string, string | number | string[]>;

// One page of a music list. The rows on screen stay while the next search, filter or page
// loads. A single row, loaded for the total on a tab, never stands in for a whole page.
function useMusicList(view: MusicView, params: MusicListParams) {
	return useQuery({
		queryKey: [view, params],
		queryFn: async ({ signal }) => {
			const response = await api.get(`/music/${view}`, {
				params,
				paramsSerializer: REPEATED_PARAMS,
				signal,
			});
			return response.data as MusicListPage;
		},
		placeholderData: (previous) =>
			previous?.limit === params.limit ? previous : undefined,
	});
}

export default function MusicPage() {
	// The view picked on this page. Until one is picked, a genre link from an album page,
	// which carries ?view=albums, opens the albums view.
	const [pickedView, setView] = useState<MusicView | null>(null);
	const addressSearch = useAddressSearch();
	const view: MusicView =
		pickedView ??
		(new URLSearchParams(addressSearch).get("view") === "albums"
			? "albums"
			: "artists");
	const [page, setPage] = useState(1);
	const { searchText, searchTerm, changeSearchText } = useDebouncedSearch(
		() => setPage(1),
	);
	const [statusFilter, setStatusFilter] = useState<string>("all");
	// Chosen genres, all of which must match. They filter artists and albums, tracks carry none.
	const [genreFilter, changeGenreFilter] = useGenreFilter(() => setPage(1));
	const genreView = view !== "tracks";
	const [isSelectionMode, setIsSelectionMode] = useState(false);
	const [showImportModal, setShowImportModal] = useState(false);
	const { isAdmin, canManage } = usePermissions();
	const canBulkManage = canManage("music");
	const [selectedIds, setSelectedIds] = useState<number[]>([]);
	const queryClient = useQueryClient();

	// The open view loads one page. The other views load a single row, which is enough
	// for the total shown on their tab.
	const listParams = (forView: MusicView) => {
		const params: Record<string, string | number> =
			forView === view
				? { page, limit: PAGE_SIZE }
				: { page: 1, limit: 1 };
		if (statusFilter !== "all") params.status = statusFilter;
		if (searchTerm) params.search = searchTerm;
		if (forView !== "tracks" && genreFilter.length > 0) {
			return { ...params, genre: genreFilter };
		}
		return params;
	};

	const { data: artistsData, isLoading: artistsLoading } = useMusicList(
		"artists",
		listParams("artists"),
	);
	const { data: albumsData, isLoading: albumsLoading } = useMusicList(
		"albums",
		listParams("albums"),
	);
	const { data: tracksData, isLoading: tracksLoading } = useMusicList(
		"tracks",
		listParams("tracks"),
	);

	const getPictureUrl = (artist: Artist) => {
		return (
			artist.picture_xl ||
			artist.picture_big ||
			artist.picture_medium ||
			artist.picture ||
			"/placeholder-poster.svg"
		);
	};

	const getCoverUrl = (album: Album) => {
		return (
			album.cover_xl ||
			album.cover_big ||
			album.cover_medium ||
			album.cover ||
			"/placeholder-poster.svg"
		);
	};

	const getTrackCoverUrl = (track: Track) => {
		return (
			track.album_cover_xl ||
			track.album_cover_big ||
			track.album_cover_medium ||
			track.album_cover ||
			null
		);
	};

	const getStatusBadge = (status: string, hasFile: boolean) => {
		if (hasFile) {
			return (
				<span className="px-2 py-1 text-xs rounded bg-green-500/20 text-green-400 border border-green-500/50 font-medium">
					Downloaded
				</span>
			);
		}
		if (status === "downloading") {
			return (
				<span className="px-2 py-1 text-xs rounded bg-blue-500/20 text-blue-400 border border-blue-500/50 font-medium">
					Downloading
				</span>
			);
		}
		if (status === "wanted") {
			return (
				<span className="px-2 py-1 text-xs rounded bg-yellow-500/20 text-yellow-400 border border-yellow-500/50 font-medium">
					Wanted
				</span>
			);
		}
		return (
			<span className="px-2 py-1 text-xs rounded bg-gray-500/20 text-gray-400 border border-gray-500/50 font-medium">
				{status}
			</span>
		);
	};

	// The server filters by search text and status, so each page holds only matches.
	const filteredArtists: Artist[] = artistsData?.artists || [];
	const filteredAlbums: Album[] = albumsData?.albums || [];
	const filteredTracks: Track[] = tracksData?.tracks || [];

	const activeData =
		view === "artists"
			? artistsData
			: view === "albums"
				? albumsData
				: tracksData;
	const totalItems = activeData?.total || 0;
	const totalPages = totalItems > 0 ? Math.ceil(totalItems / PAGE_SIZE) : 1;
	// Items removed elsewhere can leave the current page past the last one.
	if (activeData && page > totalPages) setPage(totalPages);

	// A filter change starts again from the first page, as a new search does, so the new
	// results never open on a page past their end.
	const changeStatusFilter = (nextFilter: string) => {
		setStatusFilter(nextFilter);
		setPage(1);
	};

	const isLoading =
		view === "artists"
			? artistsLoading
			: view === "albums"
				? albumsLoading
				: tracksLoading;
	const items =
		view === "artists"
			? filteredArtists
			: view === "albums"
				? filteredAlbums
				: filteredTracks;

	const handleToggleSelection = (itemId: number) => {
		setSelectedIds((prev) =>
			prev.includes(itemId)
				? prev.filter((id) => id !== itemId)
				: [...prev, itemId],
		);
	};

	const handleSelectAll = () => {
		if (view === "artists") {
			setSelectedIds(filteredArtists.map((a: Artist) => a.id));
		} else if (view === "albums") {
			setSelectedIds(filteredAlbums.map((a: Album) => a.id));
		} else {
			setSelectedIds(filteredTracks.map((t: Track) => t.id));
		}
	};

	const handleDeselectAll = () => {
		setSelectedIds([]);
	};

	const handleSelectionModeToggle = () => {
		setIsSelectionMode(!isSelectionMode);
		if (isSelectionMode) {
			setSelectedIds([]);
		}
	};

	const handleOperationComplete = () => {
		setIsSelectionMode(false);
		setSelectedIds([]);
		queryClient.invalidateQueries({ queryKey: ["artists"] });
		queryClient.invalidateQueries({ queryKey: ["albums"] });
		queryClient.invalidateQueries({ queryKey: ["tracks"] });
	};

	const handleSelectByTag = (ids: number[]) => {
		setSelectedIds(ids);
	};

	const handleViewChange = (newView: MusicView) => {
		setView(newView);
		setPage(1);
		setSelectedIds([]);
		setIsSelectionMode(false);
	};

	return (
		<div className="min-h-screen">
			<PageHeader
				width="wide"
				title="Music"
				description="Manage and track your music collection"
				gradientFrom="purple-600/10"
				gradientVia="pink-600/10"
				gradientTo="rose-600/10"
			/>

			{/* Content Section */}
			<div className={`${pageWidthClass("wide")} py-8`}>
				{/* Playlists, liked songs, recently played and folders */}
				<MusicNav />

				{/* Search and Actions Bar */}
				<div className="flex flex-col md:flex-row gap-4 mb-6">
					<div className="flex-1 relative">
						<Search className="absolute left-4 top-1/2 -translate-y-1/2 w-5 h-5 text-muted-foreground" />
						<input
							type="text"
							placeholder={`Search your ${view}...`}
							value={searchText}
							onChange={(e) => changeSearchText(e.target.value)}
							className="w-full pl-12 pr-4 py-3 bg-card border-2 border-border rounded-lg focus:outline-none focus:border-primary transition-colors"
						/>
					</div>
					{isAdmin && (
						<button
							onClick={() => setShowImportModal(true)}
							className="flex items-center gap-2 px-6 py-3 bg-card border-2 border-border text-foreground rounded-lg hover:bg-accent transition font-medium whitespace-nowrap cursor-pointer"
						>
							<Upload className="w-5 h-5" />
							Import Library
						</button>
					)}
					<Link
						href="/search?type=music"
						className="flex items-center gap-2 px-6 py-3 bg-primary text-primary-foreground rounded-lg hover:opacity-90 transition font-medium whitespace-nowrap"
					>
						<Plus className="w-5 h-5" />
						Add Music
					</Link>
				</div>

				{/* View Toggle and Status Filter */}
				<div className="flex flex-col md:flex-row gap-4 mb-6">
					{/* View Toggle */}
					<div className="flex gap-2 flex-wrap">
						<button
							onClick={() => handleViewChange("artists")}
							className={`flex items-center gap-2 px-4 py-2 rounded-lg font-medium transition cursor-pointer ${
								view === "artists"
									? "bg-primary text-primary-foreground shadow-lg"
									: "bg-card text-foreground hover:bg-accent"
							}`}
						>
							Artists
							{artistsData && (
								<span className="text-xs opacity-75">
									({artistsData.total})
								</span>
							)}
						</button>
						<button
							onClick={() => handleViewChange("albums")}
							className={`flex items-center gap-2 px-4 py-2 rounded-lg font-medium transition cursor-pointer ${
								view === "albums"
									? "bg-primary text-primary-foreground shadow-lg"
									: "bg-card text-foreground hover:bg-accent"
							}`}
						>
							Albums
							{albumsData && (
								<span className="text-xs opacity-75">
									({albumsData.total})
								</span>
							)}
						</button>
						<button
							onClick={() => handleViewChange("tracks")}
							className={`flex items-center gap-2 px-4 py-2 rounded-lg font-medium transition cursor-pointer ${
								view === "tracks"
									? "bg-primary text-primary-foreground shadow-lg"
									: "bg-card text-foreground hover:bg-accent"
							}`}
						>
							Tracks
							{tracksData && (
								<span className="text-xs opacity-75">
									({tracksData.total})
								</span>
							)}
						</button>
					</div>

					{/* Divider */}
					<div className="hidden md:block w-px bg-border" />

					{/* Status Filter */}
					<div className="flex gap-2 flex-wrap">
						<button
							onClick={() => changeStatusFilter("all")}
							className={`flex items-center gap-2 px-4 py-2 rounded-lg font-medium transition cursor-pointer ${
								statusFilter === "all"
									? "bg-primary text-primary-foreground shadow-lg"
									: "bg-card text-foreground hover:bg-accent"
							}`}
						>
							All
						</button>
						<button
							onClick={() => changeStatusFilter("wanted")}
							className={`flex items-center gap-2 px-4 py-2 rounded-lg font-medium transition cursor-pointer ${
								statusFilter === "wanted"
									? "bg-primary text-primary-foreground shadow-lg"
									: "bg-card text-foreground hover:bg-accent"
							}`}
						>
							Wanted
						</button>
						<button
							onClick={() => changeStatusFilter("downloading")}
							className={`flex items-center gap-2 px-4 py-2 rounded-lg font-medium transition cursor-pointer ${
								statusFilter === "downloading"
									? "bg-primary text-primary-foreground shadow-lg"
									: "bg-card text-foreground hover:bg-accent"
							}`}
						>
							Downloading
						</button>
						{genreView && (
							<GenreFilter
								library="music"
								selected={genreFilter}
								onChange={changeGenreFilter}
							/>
						)}
					</div>
				</div>

				{/* Bulk actions need manage permission for the media type */}
				{canBulkManage && (
					<div className="mb-6">
						<BulkSelectionToolbar
							mediaType={
								view === "artists"
									? "artist"
									: view === "albums"
										? "album"
										: "track"
							}
							selectedIds={selectedIds}
							totalCount={items.length}
							onSelectAll={handleSelectAll}
							onDeselectAll={handleDeselectAll}
							onSelectionModeToggle={handleSelectionModeToggle}
							isSelectionMode={isSelectionMode}
							onOperationComplete={handleOperationComplete}
							items={items}
							onSelectByTag={handleSelectByTag}
							hiddenActions={
								view === "tracks" ? TRACK_HIDDEN_ACTIONS : []
							}
						/>
					</div>
				)}

				{isLoading ? (
					<div className="text-center py-12">Loading {view}...</div>
				) : items.length === 0 ? (
					<div className="text-center py-12">
						<Music2 className="w-16 h-16 mx-auto mb-4 text-muted-foreground opacity-50" />
						<p className="text-muted-foreground mb-4">
							No {view} found in your library.
						</p>
						<Link
							href="/search?type=music"
							className="inline-flex items-center gap-2 px-6 py-3 bg-primary text-primary-foreground rounded-lg hover:opacity-90 transition font-medium"
						>
							<Plus className="w-5 h-5" />
							Add Your First{" "}
							{view === "artists"
								? "Artist"
								: view === "albums"
									? "Album"
									: "Track"}
						</Link>
					</div>
				) : (
					<>
						{view === "artists" ? (
							<div className="grid gap-4" style={posterGridStyle}>
								{filteredArtists.map((artist: Artist) => {
									const isSelected = selectedIds.includes(
										artist.id,
									);
									const CardWrapper = isSelectionMode
										? "div"
										: Link;
									const cardProps = isSelectionMode
										? {
												onClick: () =>
													handleToggleSelection(
														artist.id,
													),
											}
										: {
												href: `/music/artist/${artist.id}`,
											};

									return (
										<CardWrapper
											key={artist.id}
											{...(cardProps as any)}
											className={`bg-card text-card-foreground rounded-lg shadow border-2 overflow-hidden hover:shadow-lg transition cursor-pointer ${
												isSelected
													? "border-primary ring-2 ring-primary/50"
													: "border-border hover:border-primary/50"
											}`}
										>
											<div className="relative aspect-square">
												<Image
													src={getPictureUrl(artist)}
													alt={artist.name}
													fill
													sizes="(max-width: 640px) 50vw, (max-width: 1024px) 33vw, 20vw"
													className="object-cover"
												/>
												{isSelectionMode && (
													<div className="absolute top-2 left-2">
														<div
															className={`w-6 h-6 rounded border-2 flex items-center justify-center transition ${
																isSelected
																	? "bg-primary border-primary"
																	: "bg-black/50 border-white/50"
															}`}
														>
															{isSelected && (
																<Check className="w-4 h-4 text-white" />
															)}
														</div>
													</div>
												)}
												{artist.monitored && (
													<div className="absolute top-2 right-2 bg-primary text-primary-foreground p-1 rounded">
														<svg
															className="w-4 h-4"
															fill="currentColor"
															viewBox="0 0 20 20"
														>
															<path d="M10 12a2 2 0 100-4 2 2 0 000 4z" />
															<path
																fillRule="evenodd"
																d="M.458 10C1.732 5.943 5.522 3 10 3s8.268 2.943 9.542 7c-1.274 4.057-5.064 7-9.542 7S1.732 14.057.458 10zM14 10a4 4 0 11-8 0 4 4 0 018 0z"
																clipRule="evenodd"
															/>
														</svg>
													</div>
												)}
												{isSelectionMode && (
													<div className="absolute inset-0 bg-black/20 pointer-events-none" />
												)}
											</div>
											<div className="p-3">
												<h3
													className="font-semibold text-sm truncate"
													title={artist.name}
												>
													{artist.name}
												</h3>
												<div className="flex justify-between items-center mt-2">
													<span className="text-xs text-muted-foreground">
														{artist.nb_album}{" "}
														{artist.nb_album === 1
															? "album"
															: "albums"}
													</span>
													{artist.has_files && (
														<span className="px-2 py-1 text-xs rounded bg-green-500/20 text-green-400 border border-green-500/50 font-medium">
															Downloaded
														</span>
													)}
												</div>
												{artist.nb_fan && (
													<div className="mt-2 text-xs text-muted-foreground">
														{artist.nb_fan.toLocaleString()}{" "}
														fans
													</div>
												)}
												{artist.tags &&
													artist.tags.length > 0 && (
														<div className="mt-2 flex flex-wrap gap-1">
															{artist.tags
																.slice(0, 2)
																.map((tag) => (
																	<span
																		key={
																			tag.id
																		}
																		className="px-1.5 py-0.5 text-xs rounded"
																		style={{
																			backgroundColor:
																				tag.color
																					? `${tag.color}20`
																					: "rgba(var(--primary), 0.2)",
																			color:
																				tag.color ||
																				"rgb(var(--primary))",
																			border: `1px solid ${tag.color || "rgb(var(--primary))"}40`,
																		}}
																	>
																		{
																			tag.name
																		}
																	</span>
																))}
															{artist.tags
																.length > 2 && (
																<span className="px-1.5 py-0.5 text-xs rounded bg-muted text-muted-foreground">
																	+
																	{artist.tags
																		.length -
																		2}
																</span>
															)}
														</div>
													)}
											</div>
										</CardWrapper>
									);
								})}
							</div>
						) : view === "albums" ? (
							<div className="grid gap-4" style={posterGridStyle}>
								{filteredAlbums.map((album: Album) => {
									const isSelected = selectedIds.includes(
										album.id,
									);
									const CardWrapper = isSelectionMode
										? "div"
										: Link;
									const cardProps = isSelectionMode
										? {
												onClick: () =>
													handleToggleSelection(
														album.id,
													),
											}
										: {
												href: `/music/album/${album.id}`,
											};

									return (
										<CardWrapper
											key={album.id}
											{...(cardProps as any)}
											className={`bg-card text-card-foreground rounded-lg shadow border-2 overflow-hidden hover:shadow-lg transition cursor-pointer ${
												isSelected
													? "border-primary ring-2 ring-primary/50"
													: "border-border hover:border-primary/50"
											}`}
										>
											<div className="relative aspect-square">
												<Image
													src={getCoverUrl(album)}
													alt={album.title}
													fill
													sizes="(max-width: 640px) 50vw, (max-width: 1024px) 33vw, 20vw"
													className="object-cover"
												/>
												{isSelectionMode && (
													<div className="absolute top-2 left-2">
														<div
															className={`w-6 h-6 rounded border-2 flex items-center justify-center transition ${
																isSelected
																	? "bg-primary border-primary"
																	: "bg-black/50 border-white/50"
															}`}
														>
															{isSelected && (
																<Check className="w-4 h-4 text-white" />
															)}
														</div>
													</div>
												)}
												{album.monitored && (
													<div className="absolute top-2 right-2 bg-primary text-primary-foreground p-1 rounded">
														<svg
															className="w-4 h-4"
															fill="currentColor"
															viewBox="0 0 20 20"
														>
															<path d="M10 12a2 2 0 100-4 2 2 0 000 4z" />
															<path
																fillRule="evenodd"
																d="M.458 10C1.732 5.943 5.522 3 10 3s8.268 2.943 9.542 7c-1.274 4.057-5.064 7-9.542 7S1.732 14.057.458 10zM14 10a4 4 0 11-8 0 4 4 0 018 0z"
																clipRule="evenodd"
															/>
														</svg>
													</div>
												)}
												{isSelectionMode && (
													<div className="absolute inset-0 bg-black/20 pointer-events-none" />
												)}
											</div>
											<div className="p-3">
												<div className="flex items-center gap-1.5">
													<h3
														className="font-semibold text-sm truncate flex-1"
														title={album.title}
													>
														{album.title}
													</h3>
													{album.explicit_lyrics && (
														<div className="px-1.5 py-0.5 text-xs rounded bg-red-500/20 text-red-400 border border-red-500/50 font-bold shrink-0">
															E
														</div>
													)}
												</div>
												<p
													className="text-xs text-muted-foreground truncate mt-1"
													title={album.artist_name}
												>
													{album.artist_name}
												</p>
												<div className="flex justify-between items-center mt-2">
													<span className="text-xs text-muted-foreground">
														{album.release_date
															? new Date(
																	album.release_date,
																).getFullYear()
															: "N/A"}
													</span>
													{getStatusBadge(
														album.status,
														album.has_file,
													)}
												</div>
												{album.nb_tracks && (
													<div className="mt-2 text-xs text-muted-foreground">
														{album.nb_tracks} tracks
													</div>
												)}
												{album.tags &&
													album.tags.length > 0 && (
														<div className="mt-2 flex flex-wrap gap-1">
															{album.tags
																.slice(0, 2)
																.map((tag) => (
																	<span
																		key={
																			tag.id
																		}
																		className="px-1.5 py-0.5 text-xs rounded"
																		style={{
																			backgroundColor:
																				tag.color
																					? `${tag.color}20`
																					: "rgba(var(--primary), 0.2)",
																			color:
																				tag.color ||
																				"rgb(var(--primary))",
																			border: `1px solid ${tag.color || "rgb(var(--primary))"}40`,
																		}}
																	>
																		{
																			tag.name
																		}
																	</span>
																))}
															{album.tags.length >
																2 && (
																<span className="px-1.5 py-0.5 text-xs rounded bg-muted text-muted-foreground">
																	+
																	{album.tags
																		.length -
																		2}
																</span>
															)}
														</div>
													)}
											</div>
										</CardWrapper>
									);
								})}
							</div>
						) : view === "tracks" ? (
							<div className="grid gap-4" style={posterGridStyle}>
								{filteredTracks.map((track: Track) => {
									const isSelected = selectedIds.includes(
										track.id,
									);
									const CardWrapper = isSelectionMode
										? "div"
										: Link;
									const cardProps = isSelectionMode
										? {
												onClick: () =>
													handleToggleSelection(
														track.id,
													),
											}
										: {
												href: `/music/track/${track.id}`,
											};

									return (
										<CardWrapper
											key={track.id}
											{...(cardProps as any)}
											className={`bg-card text-card-foreground rounded-lg shadow border-2 overflow-hidden hover:shadow-lg transition cursor-pointer ${
												isSelected
													? "border-primary ring-2 ring-primary/50"
													: "border-border hover:border-primary/50"
											}`}
										>
											<div className="relative aspect-square">
												{getTrackCoverUrl(track) ? (
													<Image
														src={
															getTrackCoverUrl(
																track,
															)!
														}
														alt={track.title}
														fill
														sizes="(max-width: 640px) 50vw, (max-width: 1024px) 33vw, 20vw"
														className="object-cover"
													/>
												) : (
													<div className="w-full h-full bg-accent/50 flex items-center justify-center">
														<Music2 className="w-16 h-16 text-muted-foreground/50" />
													</div>
												)}
												{isSelectionMode && (
													<div className="absolute top-2 left-2">
														<div
															className={`w-6 h-6 rounded border-2 flex items-center justify-center transition ${
																isSelected
																	? "bg-primary border-primary"
																	: "bg-black/50 border-white/50"
															}`}
														>
															{isSelected && (
																<Check className="w-4 h-4 text-white" />
															)}
														</div>
													</div>
												)}
												{isSelectionMode && (
													<div className="absolute inset-0 bg-black/20 pointer-events-none" />
												)}
											</div>
											<div className="p-3">
												<div className="flex items-center gap-1.5">
													<h3
														className="font-semibold text-sm truncate flex-1"
														title={track.title}
													>
														{track.title}
													</h3>
													{track.explicit_lyrics && (
														<div className="px-1.5 py-0.5 text-xs rounded bg-red-500/20 text-red-400 border border-red-500/50 font-bold shrink-0">
															E
														</div>
													)}
												</div>
												<p
													className="text-xs text-muted-foreground truncate mt-1"
													title={track.artist_name}
												>
													{track.artist_name}
												</p>
												{track.album_title &&
													track.album_title !==
														track.title && (
														<p
															className="text-xs text-muted-foreground truncate"
															title={
																track.album_title
															}
														>
															{track.album_title}
														</p>
													)}
												<div className="flex justify-between items-center mt-2">
													<span className="text-xs text-muted-foreground font-mono">
														{formatClock(
															track.duration,
															"--:--",
														)}
													</span>
													{track.has_file ? (
														<span className="px-2 py-1 text-xs rounded bg-green-500/20 text-green-400 border border-green-500/50 font-medium">
															Downloaded
														</span>
													) : (
														<span className="px-2 py-1 text-xs rounded bg-yellow-500/20 text-yellow-400 border border-yellow-500/50 font-medium">
															Wanted
														</span>
													)}
												</div>
											</div>
										</CardWrapper>
									);
								})}
							</div>
						) : null}
					</>
				)}

				{/* The pager shows whenever there is more than one page, even when the
				    current page holds no matches. */}
				{!isLoading && (items.length > 0 || totalPages > 1) && (
					<div className="mt-8 flex flex-col items-center gap-2">
						<div className="flex justify-center gap-2">
							<button
								onClick={() =>
									setPage((p) => Math.max(1, p - 1))
								}
								disabled={page === 1}
								className="px-4 py-2 bg-card border border-border text-foreground rounded-lg disabled:opacity-50 hover:bg-accent transition cursor-pointer"
							>
								Previous
							</button>
							<span className="px-4 py-2 text-muted-foreground">
								Page {page} of {totalPages}
							</span>
							<button
								onClick={() => setPage((p) => p + 1)}
								disabled={page >= totalPages}
								className="px-4 py-2 bg-card border border-border text-foreground rounded-lg disabled:opacity-50 hover:bg-accent transition cursor-pointer"
							>
								Next
							</button>
						</div>
						{totalItems > 0 && (
							<span className="text-sm text-muted-foreground">
								Showing {items.length} of {totalItems} {view}
							</span>
						)}
					</div>
				)}
			</div>

			{/* Library Import Modal */}
			<LibraryImportModal
				isOpen={showImportModal}
				onClose={() => setShowImportModal(false)}
				mediaType="music"
			/>
		</div>
	);
}
