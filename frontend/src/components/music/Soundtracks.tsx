"use client";

import { useState, type FormEvent } from "react";
import Link from "next/link";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
	Clapperboard,
	Film,
	Link2,
	Loader2,
	Music2,
	Search,
	Tv,
	X,
} from "lucide-react";
import ScrollRow from "@/components/watch/ScrollRow";
import { usePermissions } from "@/contexts/PermissionContext";
import { api } from "@/lib/api";
import { apiErrorMessage } from "@/lib/apiError";
import {
	getSoundtrackFor,
	getSoundtracks,
	linkSoundtrack,
	MUSIC_LIBRARY_KEY,
	unlinkSoundtrack,
	type AlbumCard,
	type SoundtrackTitle,
} from "@/lib/api/musicLibrary";

const TMDB_POSTER = "https://image.tmdb.org/t/p/w185";

// The soundtrack albums of a movie or show as a row of covers. Nothing shows without
// albums or without permission to view music. The Watch variant links to Watch mode's
// album page and takes its focus style.
export function SoundtrackRow({
	mediaType,
	mediaId,
	variant = "library",
}: {
	mediaType: "movie" | "show";
	mediaId: number;
	variant?: "library" | "watch";
}) {
	const { hasPermission } = usePermissions();
	const canView = hasPermission("music.view");
	const { data } = useQuery({
		queryKey: [MUSIC_LIBRARY_KEY, "soundtracks", mediaType, mediaId],
		queryFn: () => getSoundtracks(mediaType, mediaId),
		enabled: canView && Number.isFinite(mediaId),
		staleTime: 5 * 60 * 1000,
	});
	const albums: AlbumCard[] = Array.isArray(data) ? data : [];
	if (albums.length === 0) return null;
	const watch = variant === "watch";
	const hrefOf = (album: AlbumCard) =>
		watch ? `/watch/album/${album.id}` : `/music/album/${album.id}`;
	const cards = albums.map((album) => (
		<Link
			key={album.id}
			href={hrefOf(album)}
			className={`${watch ? "watch-focus " : ""}flex-shrink-0 rounded-lg overflow-hidden bg-muted hover:opacity-90 transition`}
			style={{ width: watch ? 180 : 150 }}
		>
			{album.coverXlUrl || album.coverUrl ? (
				// eslint-disable-next-line @next/next/no-img-element -- Covers come from several hosts, some outside images.remotePatterns.
				<img
					src={album.coverXlUrl || album.coverUrl || ""}
					alt=""
					className="aspect-square w-full object-cover"
				/>
			) : (
				<div className="aspect-square w-full flex items-center justify-center">
					<Music2 className="w-10 h-10 text-muted-foreground" />
				</div>
			)}
			<div className="p-2">
				<p className="text-sm font-medium truncate">{album.title}</p>
				<p className="text-xs text-muted-foreground truncate">
					{[album.artistName, album.year].filter(Boolean).join(" · ")}
				</p>
			</div>
		</Link>
	));

	return (
		<section
			aria-label="Soundtrack"
			className={
				watch
					? "space-y-3"
					: "bg-card text-card-foreground rounded-lg shadow border-2 border-border p-6 space-y-4"
			}
		>
			<h2
				className={
					watch
						? "text-2xl font-semibold"
						: "text-xl font-bold flex items-center gap-2"
				}
			>
				{!watch && <Music2 className="w-6 h-6" />}
				Soundtrack
			</h2>
			{watch ? (
				<ScrollRow
					label="Soundtrack"
					itemCount={albums.length}
					className="flex gap-4 overflow-x-auto py-2"
				>
					{cards}
				</ScrollRow>
			) : (
				<div className="flex gap-4 overflow-x-auto py-2">{cards}</div>
			)}
		</section>
	);
}

interface LibraryTitle {
	id: number;
	title: string;
	year?: number | null;
	release_date?: string | null;
	first_air_date?: string | null;
}

function yearOf(title: LibraryTitle): number | null {
	if (title.year) return title.year;
	const date = title.release_date ?? title.first_air_date;
	return date ? Number(date.slice(0, 4)) || null : null;
}

// Finds a movie or show of the library to link a soundtrack album to.
function LinkTitleForm({
	albumId,
	onLinked,
}: {
	albumId: number;
	onLinked: () => void;
}) {
	const [query, setQuery] = useState("");
	const [searched, setSearched] = useState("");
	const [error, setError] = useState<string | null>(null);
	const results = useQuery({
		queryKey: ["soundtrack-title-search", searched],
		queryFn: async () => {
			const params = { search: searched, page: 1, limit: 5 };
			const [movies, shows] = await Promise.all([
				api.get("/movies", { params }).catch(() => null),
				api.get("/shows", { params }).catch(() => null),
			]);
			return [
				...((movies?.data?.movies ?? []) as LibraryTitle[]).map(
					(title) => ({ ...title, mediaType: "movie" as const }),
				),
				...((shows?.data?.shows ?? []) as LibraryTitle[]).map(
					(title) => ({ ...title, mediaType: "show" as const }),
				),
			];
		},
		enabled: searched.length > 0,
	});

	const submit = (event: FormEvent) => {
		event.preventDefault();
		setSearched(query.trim());
	};

	const link = async (mediaType: "movie" | "show", mediaId: number) => {
		setError(null);
		try {
			await linkSoundtrack(albumId, mediaType, mediaId);
			setQuery("");
			setSearched("");
			onLinked();
		} catch (cause) {
			setError(apiErrorMessage(cause, "The link could not be saved."));
		}
	};

	return (
		<div className="space-y-2">
			<form onSubmit={submit} className="flex gap-2">
				<input
					value={query}
					onChange={(event) => setQuery(event.target.value)}
					placeholder="Find a movie or show"
					aria-label="Find a movie or show"
					className="flex-1 min-w-0 px-3 py-2 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm"
				/>
				<button
					type="submit"
					disabled={!query.trim()}
					aria-label="Search titles"
					className="p-2 rounded-lg bg-muted hover:bg-accent transition cursor-pointer disabled:opacity-50"
				>
					<Search className="w-4 h-4" />
				</button>
			</form>
			{results.isFetching && (
				<Loader2 className="w-4 h-4 animate-spin text-muted-foreground" />
			)}
			{results.data && results.data.length === 0 && (
				<p className="text-xs text-muted-foreground">
					No movie or show in the library matches.
				</p>
			)}
			{results.data && results.data.length > 0 && (
				<ul className="space-y-1" aria-label="Titles to link">
					{results.data.map((title) => (
						<li key={`${title.mediaType}-${title.id}`}>
							<button
								type="button"
								onClick={() =>
									void link(title.mediaType, title.id)
								}
								className="w-full flex items-center gap-2 px-3 py-2 rounded-lg text-sm text-left hover:bg-accent transition cursor-pointer"
							>
								{title.mediaType === "movie" ? (
									<Film className="w-4 h-4" />
								) : (
									<Tv className="w-4 h-4" />
								)}
								<span className="flex-1 min-w-0 truncate">
									{title.title}
									{yearOf(title) ? ` (${yearOf(title)})` : ""}
								</span>
								<Link2 className="w-4 h-4 text-muted-foreground" />
							</button>
						</li>
					))}
				</ul>
			)}
			{error && (
				<p role="alert" className="text-xs text-destructive">
					{error}
				</p>
			)}
		</div>
	);
}

// The movies and shows an album is the soundtrack of. People who manage music can add and
// remove links.
export function SoundtrackFor({
	albumId,
	variant = "library",
}: {
	albumId: number;
	variant?: "library" | "watch";
}) {
	const queryClient = useQueryClient();
	const { hasPermission } = usePermissions();
	const canView = hasPermission("music.view");
	const canManage = hasPermission("music.manage") && variant === "library";
	const [linking, setLinking] = useState(false);
	const [error, setError] = useState<string | null>(null);
	const queryKey = [MUSIC_LIBRARY_KEY, "soundtrack-for", albumId];
	const { data } = useQuery({
		queryKey,
		queryFn: () => getSoundtrackFor(albumId),
		enabled: canView && Number.isFinite(albumId),
		staleTime: 5 * 60 * 1000,
	});
	const titles: SoundtrackTitle[] = Array.isArray(data) ? data : [];
	if (titles.length === 0 && !canManage) return null;
	const watch = variant === "watch";
	const refresh = () => {
		queryClient.invalidateQueries({ queryKey });
		queryClient.invalidateQueries({
			queryKey: [MUSIC_LIBRARY_KEY, "soundtracks"],
		});
	};
	const hrefOf = (title: SoundtrackTitle) =>
		watch
			? `/watch/${title.mediaType}/${title.id}`
			: `/${title.mediaType === "movie" ? "movies" : "shows"}/${title.id}`;

	const unlink = async (title: SoundtrackTitle) => {
		setError(null);
		try {
			await unlinkSoundtrack(albumId, title.mediaType, title.id);
			refresh();
		} catch (cause) {
			setError(apiErrorMessage(cause, "The link could not be removed."));
		}
	};

	return (
		<section
			aria-label="Soundtrack for"
			className={
				watch
					? "space-y-3"
					: "bg-card text-card-foreground rounded-lg shadow border-2 border-border p-6 space-y-3"
			}
		>
			<h3
				className={
					watch
						? "text-2xl font-semibold"
						: "text-lg font-bold flex items-center gap-2"
				}
			>
				{!watch && <Clapperboard className="w-5 h-5" />}
				Soundtrack for
			</h3>
			{titles.length === 0 && (
				<p className="text-sm text-muted-foreground">
					Not linked to a movie or show.
				</p>
			)}
			<ul className="flex flex-wrap gap-3">
				{titles.map((title) => (
					<li
						key={`${title.mediaType}-${title.id}`}
						className="flex items-center gap-2 rounded-lg bg-muted"
					>
						<Link
							href={hrefOf(title)}
							className={`${watch ? "watch-focus " : ""}flex items-center gap-2 px-3 py-2 rounded-lg hover:bg-accent transition`}
						>
							{title.posterPath ? (
								// eslint-disable-next-line @next/next/no-img-element -- TMDB posters are small and outside images.remotePatterns.
								<img
									src={`${TMDB_POSTER}${title.posterPath}`}
									alt=""
									className="w-8 h-12 rounded object-cover"
								/>
							) : title.mediaType === "movie" ? (
								<Film className="w-5 h-5" />
							) : (
								<Tv className="w-5 h-5" />
							)}
							<span className="text-sm font-medium">
								{title.title}
								{title.year ? ` (${title.year})` : ""}
							</span>
						</Link>
						{canManage && (
							<button
								type="button"
								onClick={() => void unlink(title)}
								aria-label={`Unlink ${title.title}`}
								title="Unlink"
								className="p-2 rounded-full hover:bg-accent transition cursor-pointer"
							>
								<X className="w-4 h-4" />
							</button>
						)}
					</li>
				))}
			</ul>
			{canManage &&
				(linking ? (
					<LinkTitleForm
						albumId={albumId}
						onLinked={() => {
							setLinking(false);
							refresh();
						}}
					/>
				) : (
					<button
						type="button"
						onClick={() => setLinking(true)}
						className="flex items-center gap-2 px-3 py-2 rounded-lg bg-muted hover:bg-accent transition text-sm font-medium cursor-pointer"
					>
						<Link2 className="w-4 h-4" />
						Link to a movie or show
					</button>
				))}
			{error && (
				<p role="alert" className="text-sm text-destructive">
					{error}
				</p>
			)}
		</section>
	);
}
