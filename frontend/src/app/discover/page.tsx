"use client";

import { Suspense, useRef, useState } from "react";
import { useQueries, useQuery } from "@tanstack/react-query";
import { useRouter, useSearchParams } from "next/navigation";
import { api } from "@/lib/api";
import Link from "next/link";
import Image from "next/image";
import MediaDetailModal from "@/components/MediaDetailModal";
import PageHeader from "@/components/PageHeader";
import PosterPlaceholder from "@/components/PosterPlaceholder";
import PreviewGrid from "@/components/PreviewGrid";
import DiscoverMusicPanel from "./DiscoverMusicPanel";
import DiscoverSearchResults from "./DiscoverSearchResults";
import { DiscoverGenre, useDiscoverGenres } from "./genres";
import { withSearch } from "./searchLink";
import { pageWidthClass, posterGridStyle } from "@/lib/pageLayout";
import SelectDropdown from "@/components/SelectDropdown";
import { SCOPE_ICONS, useMediaTypes } from "@/lib/mediaTypes";
import { Layers, Search, X } from "lucide-react";

interface Media {
	id: number;
	title: string;
	name?: string;
	poster_path: string | null;
	backdrop_path: string | null;
	vote_average: number;
	release_date?: string;
	first_air_date?: string;
	media_type?: string;
	anilist_id?: number;
}

const TABS = [
	{ key: "discover", label: "Discover" },
	{ key: "anime", label: "Anime" },
	{ key: "movies", label: "Movies" },
	{ key: "shows", label: "Shows" },
	{ key: "music", label: "Music" },
] as const;

type TabKey = (typeof TABS)[number]["key"];

// Typing pauses this long before the search runs and the URL takes the query.
const SEARCH_DELAY_MS = 500;

const SEARCH_FIELD_CLASS =
	"w-full flex items-center justify-between gap-2 px-4 py-3 bg-card border-2 border-border rounded-lg hover:border-primary/50 focus:outline-none focus:border-primary transition-colors font-medium cursor-pointer";

function DiscoverPageContent() {
	const router = useRouter();
	const searchParams = useSearchParams();
	const [selectedMedia, setSelectedMedia] = useState<Media | null>(null);
	const [showModal, setShowModal] = useState(false);

	// The search lives in the URL as q and type. The field shows what is typed, and the
	// search runs on searchTerm once typing pauses or the form is sent.
	const urlQuery = searchParams.get("q") || searchParams.get("query") || "";
	const mediaType = searchParams.get("type") || "all";
	const [query, setQuery] = useState(urlQuery);
	const [searchTerm, setSearchTerm] = useState(urlQuery.trim());
	// The URL query last seen and the one this page last wrote, so a link that changes the
	// URL, such as the top bar's search, fills the field while the page's own writes do not.
	const [seenUrlQuery, setSeenUrlQuery] = useState(urlQuery);
	const [writtenQuery, setWrittenQuery] = useState(urlQuery);
	if (urlQuery !== seenUrlQuery) {
		setSeenUrlQuery(urlQuery);
		if (urlQuery !== writtenQuery) {
			setQuery(urlQuery);
			setSearchTerm(urlQuery.trim());
			setWrittenQuery(urlQuery);
		}
	}
	const searchTimer = useRef<number | null>(null);
	const searching = query.trim().length > 0;

	const commitSearch = (value: string, type: string = mediaType) => {
		if (searchTimer.current !== null) {
			window.clearTimeout(searchTimer.current);
			searchTimer.current = null;
		}
		const term = value.trim();
		setSearchTerm(term);
		setWrittenQuery(term);
		router.replace(
			withSearch(
				new URLSearchParams(searchParams.toString()),
				term,
				type,
			),
			{ scroll: false },
		);
	};

	const changeQuery = (value: string) => {
		setQuery(value);
		if (searchTimer.current !== null)
			window.clearTimeout(searchTimer.current);
		searchTimer.current = window.setTimeout(
			() => commitSearch(value),
			SEARCH_DELAY_MS,
		);
	};

	const clearSearch = () => {
		setQuery("");
		commitSearch("");
	};

	const { data: mediaCatalog } = useMediaTypes();
	const mediaTypeOptions = [
		{ value: "all", label: "All", icon: Layers },
		...(mediaCatalog?.scopes ?? []).map((scope) => ({
			value: scope.search_type,
			label: scope.label,
			icon: SCOPE_ICONS[scope.id] ?? Layers,
		})),
	];

	const requestedTab = searchParams.get("tab") as TabKey | null;
	const activeTab: TabKey =
		requestedTab && TABS.some((t) => t.key === requestedTab)
			? requestedTab
			: "discover";

	// The tab lives in the URL so a view can be linked and the back button steps through
	// tabs rather than leaving the page.
	const selectTab = (key: TabKey) => {
		router.replace(
			key === "discover" ? "/discover" : `/discover?tab=${key}`,
			{ scroll: false },
		);
	};

	// Every row is gated on its own tab, so opening the page loads only what is visible
	// instead of every row for every media type at once.
	const useDiscoverQuery = (key: string[], url: string, enabled: boolean) =>
		useQuery({
			queryKey: ["discover", ...key],
			queryFn: async () => {
				const response = await api.get(url);
				return response.data;
			},
			enabled,
		});

	const onDiscover = !searching && activeTab === "discover";
	const onAnime = !searching && activeTab === "anime";
	const onMovies = !searching && activeTab === "movies";
	const onShows = !searching && activeTab === "shows";

	const trending = useDiscoverQuery(
		["trending"],
		"/discover/trending",
		onDiscover,
	);
	const popular = useDiscoverQuery(
		["popular"],
		"/discover/popular",
		onDiscover,
	);
	const topRated = useDiscoverQuery(
		["top-rated"],
		"/discover/top-rated",
		onDiscover,
	);
	const upcoming = useDiscoverQuery(
		["upcoming"],
		"/discover/upcoming",
		onDiscover,
	);

	const animeTrending = useDiscoverQuery(
		["trending", "anime"],
		"/discover/trending?media_type=anime",
		onAnime,
	);
	const animePopular = useDiscoverQuery(
		["popular", "anime"],
		"/discover/popular?media_type=anime",
		onAnime,
	);
	const animeTopRated = useDiscoverQuery(
		["top-rated", "anime"],
		"/discover/top-rated?media_type=anime",
		onAnime,
	);
	const animeUpcoming = useDiscoverQuery(
		["upcoming", "anime"],
		"/discover/upcoming?media_type=anime",
		onAnime,
	);

	const movieTrending = useDiscoverQuery(
		["trending", "movie"],
		"/discover/trending?media_type=movie",
		onMovies,
	);
	const moviePopular = useDiscoverQuery(
		["popular", "movie"],
		"/discover/popular?media_type=movie",
		onMovies,
	);
	const movieTopRated = useDiscoverQuery(
		["top-rated", "movie"],
		"/discover/top-rated?media_type=movie",
		onMovies,
	);
	const movieUpcoming = useDiscoverQuery(
		["upcoming", "movie"],
		"/discover/upcoming?media_type=movie",
		onMovies,
	);

	const showTrending = useDiscoverQuery(
		["trending", "show"],
		"/discover/trending?media_type=show",
		onShows,
	);
	const showPopular = useDiscoverQuery(
		["popular", "show"],
		"/discover/popular?media_type=show",
		onShows,
	);
	const showTopRated = useDiscoverQuery(
		["top-rated", "show"],
		"/discover/top-rated?media_type=show",
		onShows,
	);

	// The genres come from the backend, so their rows load through one useQueries call.
	const { data: genres = [] } = useDiscoverGenres();
	const genreResults = useQueries({
		queries: genres.map((genre: DiscoverGenre) => ({
			queryKey: ["discover", "genre", genre.key],
			queryFn: async () => {
				const response = await api.get(
					`/discover/genre?genre=${encodeURIComponent(genre.key)}`,
				);
				return response.data;
			},
			enabled: onDiscover,
		})),
	});
	const genreQueries = genres.map((genre, index) => ({
		...genre,
		query: genreResults[index],
	}));

	const getPosterUrl = (path: string | null, isAnime: boolean = false) => {
		if (!path) return "/placeholder-poster.svg";
		if (isAnime) return path;
		return `https://image.tmdb.org/t/p/w500${path}`;
	};

	const getTitle = (item: Media) => item.title || item.name || "Unknown";

	const getYear = (item: Media) => {
		const date = item.release_date || item.first_air_date;
		return date ? new Date(date).getFullYear() : "";
	};

	const renderGenreCard = (genre: string, genreData: any, title: string) => {
		const results: Media[] = genreData?.results?.slice(0, 4) || [];
		// Four cells once results arrive. A cell with no poster shows the placeholder.
		const posters: (string | null)[] =
			results.length === 0
				? []
				: Array.from({ length: 4 }, (_, idx) => {
						const item = results[idx];
						if (!item?.poster_path) return null;
						return getPosterUrl(
							item.poster_path,
							item.media_type === "anime",
						);
					});

		return (
			<Link
				key={genre}
				href={`/discover/${genre}`}
				className="relative rounded-lg overflow-hidden aspect-3/2 group hover:shadow-xl transition transform hover:scale-105"
			>
				<div className="absolute inset-0 grid grid-cols-2 grid-rows-2 gap-1">
					{posters.map((poster, idx) =>
						poster ? (
							<div
								key={idx}
								className="bg-cover bg-center"
								style={{ backgroundImage: `url(${poster})` }}
							/>
						) : (
							<PosterPlaceholder key={idx} />
						),
					)}
					{posters.length === 0 && (
						<div className="col-span-2 row-span-2 bg-linear-to-br from-gray-700 to-gray-900" />
					)}
				</div>
				<div className="absolute inset-0 bg-linear-to-t from-black/90 via-black/50 to-transparent" />
				<div className="absolute bottom-0 left-0 right-0 p-4">
					<h3 className="text-xl font-bold text-white">{title}</h3>
				</div>
			</Link>
		);
	};

	const renderMediaGrid = (
		items: Media[],
		title: string,
		loading: boolean,
	) => (
		<div className="mb-12">
			<h2 className="text-2xl font-bold mb-4">{title}</h2>
			{loading ? (
				<div className="text-center py-12">Loading...</div>
			) : items && items.length > 0 ? (
				<PreviewGrid
					items={items}
					renderItem={(item) => {
						const isAnime = item.media_type === "anime";
						return (
							<div
								key={`${item.media_type}-${item.id}`}
								onClick={() => {
									setSelectedMedia(item);
									setShowModal(true);
								}}
								className="bg-card text-card-foreground rounded-lg shadow overflow-hidden hover:shadow-lg transition cursor-pointer"
							>
								<div className="relative aspect-2/3">
									{item.poster_path ? (
										<Image
											src={getPosterUrl(
												item.poster_path,
												isAnime,
											)}
											alt={getTitle(item)}
											fill
											sizes="(max-width: 640px) 50vw, (max-width: 1024px) 33vw, 20vw"
											className="object-cover"
										/>
									) : (
										<PosterPlaceholder className="absolute inset-0" />
									)}
								</div>
								<div className="p-3">
									<h3
										className="font-semibold text-sm truncate"
										title={getTitle(item)}
									>
										{getTitle(item)}
									</h3>
									<div className="flex justify-between items-center mt-2">
										<span className="text-xs text-muted-foreground">
											{getYear(item)}
										</span>
										{item.vote_average > 0 && (
											<div className="flex items-center text-xs">
												<svg
													className="w-4 h-4 text-yellow-400 mr-1"
													fill="currentColor"
													viewBox="0 0 20 20"
												>
													<path d="M9.049 2.927c.3-.921 1.603-.921 1.902 0l1.07 3.292a1 1 0 00.95.69h3.462c.969 0 1.371 1.24.588 1.81l-2.8 2.034a1 1 0 00-.364 1.118l1.07 3.292c.3.921-.755 1.688-1.54 1.118l-2.8-2.034a1 1 0 00-1.175 0l-2.8 2.034c-.784.57-1.838-.197-1.539-1.118l1.07-3.292a1 1 0 00-.364-1.118L2.98 8.72c-.783-.57-.38-1.81.588-1.81h3.461a1 1 0 00.951-.69l1.07-3.292z" />
												</svg>
												{item.vote_average.toFixed(1)}
											</div>
										)}
									</div>
								</div>
							</div>
						);
					}}
				/>
			) : (
				<div className="text-center py-12 text-muted-foreground">
					No content available
				</div>
			)}
		</div>
	);

	return (
		<div className="min-h-screen">
			<PageHeader
				width="wide"
				title="Discover"
				description="Explore trending and popular content, or search for a title to add to your library"
				gradientFrom="cyan-600/10"
				gradientVia="blue-600/10"
				gradientTo="indigo-600/10"
			/>

			<div className={`${pageWidthClass("wide")} pt-6`}>
				<form
					role="search"
					onSubmit={(event) => {
						event.preventDefault();
						commitSearch(query);
					}}
					className="flex flex-col sm:flex-row gap-3"
				>
					<div className="sm:w-48 shrink-0">
						<SelectDropdown
							value={mediaType}
							onChange={(type) => commitSearch(query, type)}
							ariaLabel="Media type"
							options={mediaTypeOptions}
							className={SEARCH_FIELD_CLASS}
						/>
					</div>
					<div className="relative flex-1">
						<Search className="absolute left-4 top-1/2 -translate-y-1/2 w-5 h-5 text-muted-foreground pointer-events-none" />
						<input
							type="text"
							value={query}
							onChange={(event) =>
								changeQuery(event.target.value)
							}
							onKeyDown={(event) => {
								if (event.key === "Escape" && query) {
									event.preventDefault();
									clearSearch();
								}
							}}
							placeholder="Search for movies, shows, anime, or music..."
							aria-label="Search for a title"
							className="w-full pl-12 pr-12 py-3 bg-card border-2 border-border rounded-lg focus:outline-none focus:border-primary transition-colors"
						/>
						{query && (
							<button
								type="button"
								onClick={clearSearch}
								aria-label="Clear search"
								className="absolute right-3 top-1/2 -translate-y-1/2 p-1 rounded-lg text-muted-foreground hover:text-foreground hover:bg-muted transition cursor-pointer"
							>
								<X className="w-5 h-5" />
							</button>
						)}
					</div>
					<button
						type="submit"
						className="px-6 py-3 bg-primary text-primary-foreground rounded-lg hover:opacity-90 transition font-medium cursor-pointer"
					>
						Search
					</button>
				</form>
			</div>

			{searching ? (
				<div className={`${pageWidthClass("wide")} py-8`}>
					<DiscoverSearchResults
						query={searchTerm}
						mediaType={mediaType}
						waiting={searchTerm === ""}
					/>
				</div>
			) : (
				<>
					<div className={`${pageWidthClass("wide")} pt-6`}>
						{/* Horizontal scroll only. The tabs overlap the bottom border by a pixel, which would otherwise add a vertical scrollbar. */}
						<div className="flex gap-1 border-b border-border overflow-x-auto overflow-y-hidden">
							{TABS.map((tab) => {
								const active = activeTab === tab.key;
								return (
									<button
										key={tab.key}
										onClick={() => selectTab(tab.key)}
										className={`relative flex items-center gap-2 px-4 py-3 text-sm font-medium border-b-2 -mb-px transition cursor-pointer ${
											active
												? "border-primary text-foreground"
												: "border-transparent text-muted-foreground hover:text-foreground hover:border-border"
										}`}
									>
										{tab.label}
									</button>
								);
							})}
						</div>
					</div>

					<div className={`${pageWidthClass("wide")} py-8`}>
						{activeTab === "discover" && (
							<>
								<div className="mb-12">
									<h2 className="text-2xl font-bold mb-4">
										Browse by Category
									</h2>
									<div
										className="grid gap-4"
										style={posterGridStyle}
									>
										{genreQueries.map((genre) =>
											renderGenreCard(
												genre.key,
												genre.query.data,
												genre.label,
											),
										)}
									</div>
								</div>

								{renderMediaGrid(
									trending.data?.results || [],
									"Trending Now",
									trending.isLoading,
								)}
								{renderMediaGrid(
									popular.data?.results || [],
									"Popular Across All Media",
									popular.isLoading,
								)}
								{renderMediaGrid(
									topRated.data?.results || [],
									"Top Rated",
									topRated.isLoading,
								)}
								{renderMediaGrid(
									upcoming.data?.results || [],
									"Upcoming Movies",
									upcoming.isLoading,
								)}
							</>
						)}

						{activeTab === "anime" && (
							<>
								{renderMediaGrid(
									animeTrending.data?.results || [],
									"Trending Anime",
									animeTrending.isLoading,
								)}
								{renderMediaGrid(
									animePopular.data?.results || [],
									"Popular Anime",
									animePopular.isLoading,
								)}
								{renderMediaGrid(
									animeTopRated.data?.results || [],
									"Top Rated Anime",
									animeTopRated.isLoading,
								)}
								{renderMediaGrid(
									animeUpcoming.data?.results || [],
									"Upcoming Anime",
									animeUpcoming.isLoading,
								)}
							</>
						)}

						{activeTab === "movies" && (
							<>
								{renderMediaGrid(
									movieTrending.data?.results || [],
									"Trending Movies",
									movieTrending.isLoading,
								)}
								{renderMediaGrid(
									moviePopular.data?.results || [],
									"Popular Movies",
									moviePopular.isLoading,
								)}
								{renderMediaGrid(
									movieTopRated.data?.results || [],
									"Top Rated Movies",
									movieTopRated.isLoading,
								)}
								{renderMediaGrid(
									movieUpcoming.data?.results || [],
									"Upcoming Movies",
									movieUpcoming.isLoading,
								)}
							</>
						)}

						{activeTab === "shows" && (
							<>
								{renderMediaGrid(
									showTrending.data?.results || [],
									"Trending TV Shows",
									showTrending.isLoading,
								)}
								{renderMediaGrid(
									showPopular.data?.results || [],
									"Popular TV Shows",
									showPopular.isLoading,
								)}
								{renderMediaGrid(
									showTopRated.data?.results || [],
									"Top Rated TV Shows",
									showTopRated.isLoading,
								)}
							</>
						)}

						{activeTab === "music" && <DiscoverMusicPanel />}
					</div>
				</>
			)}

			<MediaDetailModal
				media={selectedMedia}
				isOpen={showModal}
				onClose={() => {
					setShowModal(false);
					setSelectedMedia(null);
				}}
			/>
		</div>
	);
}

export default function DiscoverPage() {
	// useSearchParams requires a suspense boundary during prerendering.
	return (
		<Suspense fallback={<div className="min-h-screen" />}>
			<DiscoverPageContent />
		</Suspense>
	);
}
