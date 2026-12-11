"use client";

import Image from "next/image";
import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ArrowUpDown, Loader2, SearchX } from "lucide-react";
import { api } from "@/lib/api";
import MediaDetailModal from "@/components/MediaDetailModal";
import SelectDropdown from "@/components/SelectDropdown";
import { formatClock } from "@/lib/format";
import { posterGridStyle } from "@/lib/pageLayout";

interface SearchResult {
	id: number;
	title: string;
	name?: string;
	overview: string;
	poster_path: string | null;
	backdrop_path: string | null;
	release_date?: string;
	first_air_date?: string;
	vote_average: number;
	popularity?: number;
	media_type?: string;
	nb_fan?: number;
	nb_album?: number;
	nb_tracks?: number;
	artist_name?: string;
	album_name?: string;
	duration?: number;
}

type MusicFilter = "all" | "artist" | "album" | "track";

const MUSIC_FILTERS: { value: MusicFilter; label: string }[] = [
	{ value: "all", label: "All" },
	{ value: "artist", label: "Artists" },
	{ value: "album", label: "Albums" },
	{ value: "track", label: "Tracks" },
];

const MUSIC_SORTS = [
	{ value: "popularity", label: "Popularity" },
	{ value: "fans-desc", label: "Fans (High to Low)" },
	{ value: "fans-asc", label: "Fans (Low to High)" },
	{ value: "albums-desc", label: "Albums (Most)" },
	{ value: "tracks-desc", label: "Tracks (Most)" },
	{ value: "release-desc", label: "Release Date (Newest)" },
	{ value: "release-asc", label: "Release Date (Oldest)" },
	{ value: "title", label: "Name (A-Z)" },
];

const MEDIA_SORTS = [
	{ value: "popularity", label: "Popularity" },
	{ value: "rating-desc", label: "Rating (High to Low)" },
	{ value: "rating-asc", label: "Rating (Low to High)" },
	{ value: "release-desc", label: "Release Date (Newest)" },
	{ value: "release-asc", label: "Release Date (Oldest)" },
	{ value: "title", label: "Title (A-Z)" },
];

const releaseOf = (result: SearchResult) =>
	result.release_date || result.first_air_date || "";

export function sortResults(
	results: SearchResult[],
	sortBy: string,
): SearchResult[] {
	const sorted = [...results];
	switch (sortBy) {
		case "rating-desc":
			return sorted.sort(
				(a, b) => (b.vote_average || 0) - (a.vote_average || 0),
			);
		case "rating-asc":
			return sorted.sort(
				(a, b) => (a.vote_average || 0) - (b.vote_average || 0),
			);
		case "release-desc":
			return sorted.sort((a, b) =>
				releaseOf(b).localeCompare(releaseOf(a)),
			);
		case "release-asc":
			return sorted.sort((a, b) =>
				releaseOf(a).localeCompare(releaseOf(b)),
			);
		case "title":
			return sorted.sort((a, b) =>
				(a.title || a.name || "")
					.toLowerCase()
					.localeCompare((b.title || b.name || "").toLowerCase()),
			);
		case "fans-desc":
			return sorted.sort((a, b) => (b.nb_fan || 0) - (a.nb_fan || 0));
		case "fans-asc":
			return sorted.sort((a, b) => (a.nb_fan || 0) - (b.nb_fan || 0));
		case "albums-desc":
			return sorted.sort((a, b) => (b.nb_album || 0) - (a.nb_album || 0));
		case "tracks-desc":
			return sorted.sort(
				(a, b) => (b.nb_tracks || 0) - (a.nb_tracks || 0),
			);
		case "popularity":
		default:
			return sorted.sort(
				(a, b) =>
					(b.popularity || b.nb_fan || 0) -
					(a.popularity || a.nb_fan || 0),
			);
	}
}

const getPosterUrl = (path: string | null) => {
	// next/image rejects data: URIs, so the placeholder is a real asset.
	if (!path) return "/placeholder-poster.svg";
	if (path.startsWith("http://") || path.startsWith("https://")) {
		return path;
	}
	return `https://image.tmdb.org/t/p/w500${path}`;
};

const isMusicType = (type?: string) =>
	type === "artist" || type === "album" || type === "track";

// The line under a result's title, by what kind of result it is.
function resultDetail(result: SearchResult) {
	if (result.media_type === "artist")
		return result.nb_album ? `${result.nb_album} albums` : "Artist";
	if (result.media_type === "track")
		return result.duration ? formatClock(result.duration, "") : "Track";
	if (result.media_type === "album")
		return (
			[
				result.nb_tracks ? `${result.nb_tracks} tracks` : null,
				result.release_date
					? new Date(result.release_date).getFullYear()
					: null,
			]
				.filter(Boolean)
				.join(" · ") || "Album"
		);
	const date = result.release_date || result.first_air_date;
	return date ? new Date(date).getFullYear() : "";
}

// Search results of the Discover page for a query, with sorting, the music kind filter and
// the detail dialog that adds or requests a title.
export default function DiscoverSearchResults({
	query,
	mediaType,
	waiting,
}: {
	query: string;
	mediaType: string;
	// The query is still being typed, so results for it have not been asked for yet.
	waiting: boolean;
}) {
	const [musicFilter, setMusicFilter] = useState<MusicFilter>("all");
	const [sortBy, setSortBy] = useState("popularity");
	const [selectedMedia, setSelectedMedia] = useState<SearchResult | null>(
		null,
	);
	const [showModal, setShowModal] = useState(false);
	const isMusic = mediaType === "music";
	const sortOptions = (isMusic ? MUSIC_SORTS : MEDIA_SORTS).map((option) => ({
		...option,
		icon: ArrowUpDown,
	}));

	const { data: searchResults, isLoading } = useQuery({
		queryKey: ["search", query, mediaType],
		queryFn: async () => {
			const response = await api.get("/search/", {
				params: { query, media_type: mediaType },
			});
			return response.data as SearchResult[];
		},
		enabled: query.length > 0,
	});

	const sortedResults = useMemo(() => {
		if (!searchResults) return [];
		const kept =
			isMusic && musicFilter !== "all"
				? searchResults.filter(
						(result) => result.media_type === musicFilter,
					)
				: searchResults;
		return sortResults(kept, sortBy);
	}, [searchResults, sortBy, isMusic, musicFilter]);

	if (waiting || isLoading) {
		return (
			<div className="flex items-center justify-center gap-2 py-12 text-muted-foreground">
				<Loader2 className="w-5 h-5 animate-spin" />
				Searching...
			</div>
		);
	}

	return (
		<div>
			<div className="flex justify-between items-center mb-4 flex-wrap gap-4">
				<h2 className="text-2xl font-bold">
					Results for &ldquo;{query}&rdquo;
					<span className="text-sm font-normal text-muted-foreground ml-3">
						{sortedResults.length} result
						{sortedResults.length !== 1 ? "s" : ""} found
					</span>
				</h2>
				<div className="flex items-center gap-4 flex-wrap">
					{isMusic && (
						<div className="flex items-center gap-1 bg-card border-2 border-border rounded-lg p-1">
							{MUSIC_FILTERS.map((filter) => (
								<button
									key={filter.value}
									onClick={() => setMusicFilter(filter.value)}
									className={`px-3 py-1.5 rounded-md text-sm font-medium transition-colors cursor-pointer ${
										musicFilter === filter.value
											? "bg-primary text-primary-foreground"
											: "text-muted-foreground hover:text-foreground hover:bg-muted"
									}`}
								>
									{filter.label}
								</button>
							))}
						</div>
					)}
					<div className="w-56">
						<SelectDropdown
							value={sortBy}
							onChange={setSortBy}
							ariaLabel="Sort results"
							options={sortOptions}
						/>
					</div>
				</div>
			</div>

			{sortedResults.length === 0 ? (
				<div className="bg-card text-card-foreground rounded-lg shadow border border-border p-12 text-center">
					<SearchX className="w-10 h-10 text-muted-foreground mx-auto mb-4" />
					<h3 className="text-xl font-bold mb-2">Nothing found</h3>
					<p className="text-muted-foreground">
						Try another title, or pick a different media type.
					</p>
				</div>
			) : (
				<div className="grid gap-4" style={posterGridStyle}>
					{sortedResults.map((result) => (
						<div
							key={`${result.media_type}-${result.id}`}
							onClick={() => {
								setSelectedMedia(result);
								setShowModal(true);
							}}
							className="bg-card text-card-foreground rounded-lg shadow border-2 border-border overflow-hidden hover:shadow-lg hover:border-primary/50 transition cursor-pointer"
						>
							<div className="relative aspect-2/3">
								<Image
									src={getPosterUrl(result.poster_path)}
									alt={
										result.title ||
										result.name ||
										"Search result"
									}
									className="w-full h-full object-cover"
									width={500}
									height={750}
								/>
							</div>
							<div className="p-3">
								<h3 className="font-semibold text-sm truncate">
									{result.title || result.name}
								</h3>
								{(result.media_type === "track" ||
									result.media_type === "album") &&
									result.artist_name && (
										<p className="text-xs text-muted-foreground truncate">
											{result.artist_name}
										</p>
									)}
								<div className="flex justify-between items-center mt-2">
									<span className="text-xs text-muted-foreground">
										{resultDetail(result)}
									</span>
									{isMusicType(result.media_type) ? (
										<span className="text-xs text-muted-foreground capitalize">
											{result.media_type}
										</span>
									) : (
										<div className="flex items-center text-xs">
											<svg
												className="w-4 h-4 text-yellow-400 mr-1"
												fill="currentColor"
												viewBox="0 0 20 20"
											>
												<path d="M9.049 2.927c.3-.921 1.603-.921 1.902 0l1.07 3.292a1 1 0 00.95.69h3.462c.969 0 1.371 1.24.588 1.81l-2.8 2.034a1 1 0 00-.364 1.118l1.07 3.292c.3.921-.755 1.688-1.54 1.118l-2.8-2.034a1 1 0 00-1.175 0l-2.8 2.034c-.784.57-1.838-.197-1.539-1.118l1.07-3.292a1 1 0 00-.364-1.118L2.98 8.72c-.783-.57-.38-1.81.588-1.81h3.461a1 1 0 00.951-.69l1.07-3.292z" />
											</svg>
											{result.vote_average > 0 ? (
												<span>
													{result.vote_average.toFixed(
														1,
													)}
												</span>
											) : (
												<span className="text-muted-foreground">
													-
												</span>
											)}
										</div>
									)}
								</div>
							</div>
						</div>
					))}
				</div>
			)}

			<MediaDetailModal
				media={selectedMedia}
				isOpen={showModal}
				onClose={() => {
					setShowModal(false);
					setSelectedMedia(null);
				}}
				defaultMediaType={mediaType}
			/>
		</div>
	);
}
