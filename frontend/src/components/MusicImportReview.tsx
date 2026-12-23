"use client";

import Image from "next/image";
import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { apiErrorMessage } from "@/lib/apiError";
import { AlertCircle, Check, Loader2, Music2, Search } from "lucide-react";

export interface MusicCandidate {
	deezer_id: number;
	title: string;
	artist_name?: string | null;
	cover?: string | null;
	year?: number | null;
	nb_tracks?: number | null;
	score?: number | null;
}

export interface ScannedTrackFile {
	file_path: string;
	file_name?: string | null;
	file_size?: number | null;
	artist?: string | null;
	album_artist?: string | null;
	album?: string | null;
	disc?: number | null;
	track?: number | null;
	title?: string | null;
	year?: number | null;
}

export interface MusicAlbum {
	key: string;
	artist: string | null;
	album: string | null;
	year: number | null;
	folder: string;
	files: ScannedTrackFile[];
	match: MusicCandidate | null;
	alternatives: MusicCandidate[];
	matched_track_count: number;
	total_track_count: number;
	unmatched_files: string[];
	match_error?: string | null;
	// Every matched track already has a file in the library, so importing it skips every file.
	in_library?: boolean;
}

// An album selected by default and by Select All, one with a match that is not in the library yet.
export const isImportable = (album: MusicAlbum) =>
	Boolean(album.match) && !album.in_library;

export interface MusicScanResult {
	scanned_count: number;
	skipped_count: number;
	album_count: number;
	matched_count: number;
	unmatched_count: number;
	albums: MusicAlbum[];
}

interface MusicImportReviewProps {
	albums: MusicAlbum[];
	skippedCount: number;
	selectedKeys: Set<string>;
	onToggle: (key: string) => void;
	onToggleAll: () => void;
	// Replaces one album after its match changed, keeping its place in the list.
	onAlbumChange: (album: MusicAlbum) => void;
}

const fileNameOf = (path: string) => path.split(/[\\/]/).pop() || path;

// The album review of a music library import. Each row shows what the scan detected, the
// Deezer album it matched, how many of that album's tracks have a file, and a way to choose
// another Deezer album from the alternatives or a search.
export default function MusicImportReview({
	albums,
	skippedCount,
	selectedKeys,
	onToggle,
	onToggleAll,
	onAlbumChange,
}: MusicImportReviewProps) {
	const matchedAlbums = albums.filter((album) => album.match);
	const unmatchedCount = albums.length - matchedAlbums.length;
	const inLibraryCount = albums.filter((album) => album.in_library).length;
	const importableAlbums = albums.filter(isImportable);
	const allSelected =
		importableAlbums.length > 0 &&
		importableAlbums.every((album) => selectedKeys.has(album.key));

	if (albums.length === 0) {
		return (
			<div className="flex flex-col items-center justify-center py-12">
				<Music2 size={48} className="text-zinc-500 mb-4" />
				<p className="text-lg">No new audio files found</p>
				{skippedCount > 0 && (
					<p className="text-sm text-zinc-400 mt-2">
						{skippedCount} files are already in the library
					</p>
				)}
			</div>
		);
	}

	return (
		<div className="space-y-4">
			<div className="flex items-center justify-between">
				<div>
					<p className="text-lg font-medium">
						Found {matchedAlbums.length} matched albums
					</p>
					{unmatchedCount > 0 && (
						<p className="text-sm text-yellow-500">
							{unmatchedCount} albums could not be matched
						</p>
					)}
					{skippedCount > 0 && (
						<p className="text-sm text-zinc-400">
							{skippedCount} files are already in the library
						</p>
					)}
					{inLibraryCount > 0 && (
						<p className="text-sm text-zinc-400">
							{inLibraryCount} albums are already in the library
						</p>
					)}
				</div>
				{importableAlbums.length > 0 && (
					<button
						onClick={onToggleAll}
						className="text-sm text-blue-400 hover:text-blue-300 cursor-pointer"
					>
						{allSelected ? "Deselect All" : "Select All"}
					</button>
				)}
			</div>

			<div className="space-y-2 max-h-96 overflow-y-auto">
				{albums.map((album) => (
					<MusicAlbumRow
						key={album.key}
						album={album}
						selected={selectedKeys.has(album.key)}
						onToggle={() => onToggle(album.key)}
						onAlbumChange={onAlbumChange}
					/>
				))}
			</div>
		</div>
	);
}

interface MusicAlbumRowProps {
	album: MusicAlbum;
	selected: boolean;
	onToggle: () => void;
	onAlbumChange: (album: MusicAlbum) => void;
}

function MusicAlbumRow({
	album,
	selected,
	onToggle,
	onAlbumChange,
}: MusicAlbumRowProps) {
	const [isChanging, setIsChanging] = useState(false);
	const [query, setQuery] = useState(
		[album.artist, album.album].filter(Boolean).join(" "),
	);
	const match = album.match;

	const searchMutation = useMutation({
		meta: { inlineError: true },
		mutationFn: async (searchQuery: string) => {
			const response = await api.get("/library-import/music/search", {
				params: { query: searchQuery },
			});
			return response.data as MusicCandidate[];
		},
	});

	const matchMutation = useMutation({
		meta: { inlineError: true },
		mutationFn: async (deezerAlbumId: number) => {
			const response = await api.post("/library-import/music/match", {
				deezer_album_id: deezerAlbumId,
				files: album.files,
			});
			return response.data as MusicAlbum;
		},
		onSuccess: (rematched) => {
			const previous = match ? [match] : [];
			const alternatives = [...previous, ...album.alternatives].filter(
				(candidate, index, list) =>
					candidate.deezer_id !== rematched.match?.deezer_id &&
					list.findIndex(
						(other) => other.deezer_id === candidate.deezer_id,
					) === index,
			);
			onAlbumChange({
				...rematched,
				key: album.key,
				alternatives,
			});
			setIsChanging(false);
		},
	});

	const runSearch = () => {
		if (query.trim()) searchMutation.mutate(query.trim());
	};

	const candidates = searchMutation.data ?? album.alternatives;

	return (
		<div className="p-3 bg-zinc-800 rounded">
			<div className="flex items-start gap-3">
				<input
					type="checkbox"
					checked={selected}
					disabled={!match}
					onChange={onToggle}
					aria-label={`Include ${album.album || album.folder}`}
					className="accent-blue-500 mt-1"
				/>
				{match?.cover ? (
					<Image
						src={match.cover}
						alt={match.title}
						className="w-12 h-12 object-cover rounded shrink-0"
						width={48}
						height={48}
					/>
				) : (
					<div className="w-12 h-12 rounded bg-zinc-900 flex items-center justify-center shrink-0">
						<Music2 size={20} className="text-zinc-500" />
					</div>
				)}
				<div className="grid grid-cols-1 md:grid-cols-3 gap-3 flex-1 min-w-0">
					<div className="min-w-0">
						<p className="text-xs text-zinc-500">Detected</p>
						<p className="font-medium truncate">
							{album.album || fileNameOf(album.folder)}
						</p>
						<p className="text-sm text-zinc-400 truncate">
							{album.artist || "Unknown artist"}
							{album.year ? ` (${album.year})` : ""}
						</p>
					</div>
					<div className="min-w-0">
						<p className="text-xs text-zinc-500">Deezer match</p>
						{match ? (
							<>
								<p className="font-medium truncate">
									{match.title}
								</p>
								<p className="text-sm text-zinc-400 truncate">
									{match.artist_name}
									{match.year ? ` (${match.year})` : ""}
								</p>
							</>
						) : album.match_error ? (
							<p className="text-sm text-red-400">
								{album.match_error}
							</p>
						) : (
							<p className="text-sm text-yellow-500">
								No match found
							</p>
						)}
					</div>
					<div className="min-w-0">
						<p className="text-xs text-zinc-500">Tracks</p>
						<p className="text-sm">
							{match
								? `${album.matched_track_count} of ${album.total_track_count} matched`
								: `${album.files.length} files`}
						</p>
						{album.in_library && (
							<p className="flex items-center gap-1 text-sm text-green-500">
								<Check size={16} className="shrink-0" />
								Already in library
							</p>
						)}
						<button
							onClick={() => setIsChanging((open) => !open)}
							className="text-sm text-blue-400 hover:text-blue-300 cursor-pointer"
						>
							{isChanging
								? "Cancel"
								: match
									? "Change Match"
									: "Find Match"}
						</button>
					</div>
				</div>
			</div>

			{album.unmatched_files.length > 0 && match && (
				<details className="mt-3">
					<summary className="cursor-pointer text-sm text-yellow-500 hover:text-white">
						{album.unmatched_files.length} files match no track
					</summary>
					<div className="mt-2 space-y-1">
						{album.unmatched_files.map((path) => (
							<div
								key={path}
								className="text-sm text-zinc-500 truncate"
							>
								{fileNameOf(path)}
							</div>
						))}
					</div>
				</details>
			)}

			{isChanging && (
				<div className="mt-3 pt-3 border-t border-zinc-700 space-y-3">
					<div className="flex gap-2">
						<input
							type="text"
							value={query}
							onChange={(e) => setQuery(e.target.value)}
							onKeyDown={(e) => {
								if (e.key === "Enter") runSearch();
							}}
							placeholder="Search Deezer albums"
							className="flex-1 min-w-0 bg-zinc-800 border border-zinc-700 rounded px-4 py-2 focus:outline-none focus:border-blue-500"
						/>
						<button
							onClick={runSearch}
							disabled={!query.trim() || searchMutation.isPending}
							aria-label="Search"
							className="px-4 py-2 bg-zinc-800 border border-zinc-700 rounded hover:bg-zinc-700 transition-colors cursor-pointer disabled:opacity-50"
						>
							{searchMutation.isPending ? (
								<Loader2 size={20} className="animate-spin" />
							) : (
								<Search size={20} />
							)}
						</button>
					</div>
					{(searchMutation.isError || matchMutation.isError) && (
						<div className="flex items-center gap-2 text-sm text-red-400">
							<AlertCircle size={16} className="shrink-0" />
							{apiErrorMessage(
								searchMutation.error ?? matchMutation.error,
								"The Deezer lookup failed",
							)}
						</div>
					)}
					{candidates.length === 0 ? (
						<p className="text-sm text-zinc-400">
							{searchMutation.isSuccess
								? "No albums found"
								: "Search Deezer to choose an album"}
						</p>
					) : (
						<div className="space-y-1">
							{candidates.map((candidate) => (
								<button
									key={candidate.deezer_id}
									onClick={() =>
										matchMutation.mutate(
											candidate.deezer_id,
										)
									}
									disabled={matchMutation.isPending}
									className="w-full flex items-center gap-3 p-2 rounded hover:bg-zinc-700 transition-colors cursor-pointer text-left disabled:opacity-50"
								>
									{candidate.cover ? (
										<Image
											src={candidate.cover}
											alt={candidate.title}
											className="w-12 h-12 object-cover rounded shrink-0"
											width={48}
											height={48}
										/>
									) : (
										<div className="w-12 h-12 rounded bg-zinc-900 flex items-center justify-center shrink-0">
											<Music2
												size={20}
												className="text-zinc-500"
											/>
										</div>
									)}
									<div className="flex-1 min-w-0">
										<p className="font-medium truncate">
											{candidate.title}
										</p>
										<p className="text-sm text-zinc-400 truncate">
											{candidate.artist_name}
											{candidate.year
												? ` (${candidate.year})`
												: ""}
											{candidate.nb_tracks
												? `, ${candidate.nb_tracks} tracks`
												: ""}
										</p>
									</div>
									{matchMutation.isPending &&
										matchMutation.variables ===
											candidate.deezer_id && (
											<Loader2
												size={20}
												className="animate-spin text-blue-500 shrink-0"
											/>
										)}
								</button>
							))}
						</div>
					)}
				</div>
			)}
		</div>
	);
}
