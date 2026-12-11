"use client";

import { useCallback, useEffect, useState, type ReactNode } from "react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import {
	Disc3,
	ListMusic,
	Loader2,
	Mic2,
	X,
	type LucideIcon,
} from "lucide-react";
import SelectDropdown, { type SelectOption } from "@/components/SelectDropdown";
import {
	BROWSE_QUERY_KEY,
	EMPTY_FILTERS,
	getBrowseArtists,
	getBrowseOptions,
	type ArtistSort,
	type BrowseArtist,
} from "@/lib/api/watchBrowse";
import { listPlaylists, type PlaylistSummary } from "@/lib/api/musicLibrary";
import { formatDuration } from "@/lib/format";
import {
	BROWSE_LINK,
	BrowseGrid,
	GenreChips,
	LoadMoreSentinel,
	WATCH_CONTENT_PADDING,
	countLabel,
	useLoadMore,
	type BrowseSettings,
} from "./WatchBrowse";
import { POSTER_CARD_WIDTH } from "./WatchCard";
import {
	WatchEmptyState,
	watchDropdownClass,
	watchSmallButton,
} from "./WatchPageParts";
import WatchBrowseBanner from "./WatchBrowseBanner";
import { ShuffleButton } from "./WatchRow";
import { useBrowseSettings } from "./useBrowseSettings";

// The Music page of Watch mode, with every album, every artist and every playlist the profile
// may play. An artist opens the Albums tab filtered to that artist.

type MusicTab = "albums" | "artists" | "playlists";

const TABS: { id: MusicTab; label: string; icon: LucideIcon }[] = [
	{ id: "albums", label: "Albums", icon: Disc3 },
	{ id: "artists", label: "Artists", icon: Mic2 },
	{ id: "playlists", label: "Playlists", icon: ListMusic },
];

const ALBUM_SETTINGS: BrowseSettings = { sort: "added", ...EMPTY_FILTERS };

interface ArtistSettings {
	sort: ArtistSort;
	genres: string[];
}

const ARTIST_SETTINGS: ArtistSettings = { sort: "name", genres: [] };

const ARTIST_SORTS: SelectOption<ArtistSort>[] = [
	{ value: "name", label: "Name" },
	{ value: "added", label: "Recently added" },
];

function tabOf(value: string | null): MusicTab {
	return value === "artists" || value === "playlists" ? value : "albums";
}

function TabBar({
	current,
	onSelect,
}: {
	current: MusicTab;
	onSelect: (tab: MusicTab) => void;
}) {
	return (
		<div role="tablist" aria-label="Music" className="flex flex-wrap gap-2">
			{TABS.map((tab) => {
				const active = tab.id === current;
				return (
					<button
						key={tab.id}
						type="button"
						role="tab"
						aria-selected={active}
						onClick={() => onSelect(tab.id)}
						className={`watch-focus inline-flex items-center gap-2 px-4 py-2 rounded-lg font-medium transition cursor-pointer ${
							active
								? "bg-white/15 text-white"
								: "text-muted-foreground hover:text-foreground hover:bg-white/10"
						}`}
						{...(active ? { "data-spatial-default": true } : {})}
					>
						<tab.icon className="w-5 h-5" />
						{tab.label}
					</button>
				);
			})}
		</div>
	);
}

function AlbumsTab({
	artistId,
	onClearArtist,
	onTotal,
}: {
	artistId: number | null;
	onClearArtist: () => void;
	onTotal: (total: number | null, artistName: string | null) => void;
}) {
	const [settings, update] = useBrowseSettings<BrowseSettings>(
		"albums",
		ALBUM_SETTINGS,
		BROWSE_LINK,
	);
	const [artistName, setArtistName] = useState<string | null>(null);
	const handleTotal = useCallback(
		(total: number | null, name: string | null) => {
			setArtistName(name);
			onTotal(total, name);
		},
		[onTotal],
	);
	return (
		<>
			{artistId !== null && (
				<div className="flex flex-wrap items-center gap-3 mb-6">
					<span className="text-lg font-semibold">
						{artistName
							? `Albums by ${artistName}`
							: "Albums by one artist"}
					</span>
					<ShuffleButton
						scope="artist"
						value={String(artistId)}
						label={`Shuffle ${artistName ?? "this artist"}`}
					/>
					<button
						type="button"
						onClick={onClearArtist}
						className={watchSmallButton}
					>
						<X className="w-4 h-4" />
						Every artist
					</button>
				</div>
			)}
			<BrowseGrid
				section="albums"
				settings={settings}
				onChange={update}
				artistId={artistId}
				emptyIcon={Disc3}
				noun={{ singular: "album", plural: "albums" }}
				onTotal={handleTotal}
				showCount
			/>
		</>
	);
}

function ArtistTile({
	artist,
	onOpen,
}: {
	artist: BrowseArtist;
	onOpen: () => void;
}) {
	return (
		<button
			type="button"
			onClick={onOpen}
			className="watch-focus group flex-shrink-0 text-center rounded-xl p-2 transition cursor-pointer hover:bg-white/5"
			style={{ width: POSTER_CARD_WIDTH }}
			aria-label={`${artist.name}, ${artist.albumCount} ${artist.albumCount === 1 ? "album" : "albums"}`}
		>
			<span
				className="block mx-auto rounded-full overflow-hidden bg-muted"
				style={{ width: "100%", aspectRatio: "1 / 1" }}
			>
				{artist.imageUrl ? (
					// eslint-disable-next-line @next/next/no-img-element -- artist picture from Deezer
					<img
						src={artist.imageUrl}
						alt=""
						loading="lazy"
						className="w-full h-full object-cover transition-transform group-hover:scale-105"
					/>
				) : (
					<span className="w-full h-full flex items-center justify-center text-muted-foreground">
						<Mic2 className="w-1/3 h-1/3" />
					</span>
				)}
			</span>
			<span className="block mt-3 font-medium truncate">
				{artist.name}
			</span>
			<span className="block text-sm text-muted-foreground">
				{artist.albumCount}{" "}
				{artist.albumCount === 1 ? "album" : "albums"}
			</span>
		</button>
	);
}

function ArtistsTab({
	onOpenArtist,
	onTotal,
}: {
	onOpenArtist: (id: number) => void;
	onTotal: (total: number | null) => void;
}) {
	const [settings, update] = useBrowseSettings<ArtistSettings>(
		"artists",
		ARTIST_SETTINGS,
	);
	const [genresOpen, setGenresOpen] = useState(settings.genres.length > 0);
	const options = useQuery({
		queryKey: [BROWSE_QUERY_KEY, "options", "albums"],
		queryFn: () => getBrowseOptions("albums"),
		staleTime: 60_000,
	});
	const query = useInfiniteQuery({
		queryKey: [BROWSE_QUERY_KEY, "artists", settings.sort, settings.genres],
		queryFn: ({ pageParam }) =>
			getBrowseArtists(settings.sort, settings.genres, pageParam),
		initialPageParam: 0,
		getNextPageParam: (lastPage, pages) =>
			lastPage.more
				? pages.reduce((count, page) => count + page.items.length, 0)
				: undefined,
		staleTime: 30_000,
	});
	const { hasNextPage, isFetchingNextPage, fetchNextPage } = query;
	const sentinelRef = useLoadMore(Boolean(hasNextPage), () => {
		if (!isFetchingNextPage) void fetchNextPage();
	});
	const total = query.data?.pages[0]?.total ?? null;
	useEffect(() => {
		onTotal(total);
	}, [onTotal, total]);
	const artists = (query.data?.pages ?? []).flatMap((page) => page.items);

	let body: ReactNode;
	if (query.isPending) {
		body = (
			<div className="flex justify-center py-24">
				<Loader2 className="w-12 h-12 animate-spin text-muted-foreground" />
			</div>
		);
	} else if (query.isError) {
		body = (
			<WatchEmptyState
				compact
				icon={Mic2}
				title="The artists could not be loaded"
				text="Check the connection and try again."
			/>
		);
	} else if (artists.length === 0) {
		body = (
			<WatchEmptyState
				compact
				icon={Mic2}
				title={
					settings.genres.length > 0
						? "No artists match these genres"
						: "No artists to play yet"
				}
				text={
					settings.genres.length > 0
						? "Choose other genres to see more."
						: "Artists show up here once their albums are in the library."
				}
			/>
		);
	} else {
		body = (
			<>
				<div className="flex flex-wrap gap-4">
					{artists.map((artist) => (
						<ArtistTile
							key={artist.id}
							artist={artist}
							onOpen={() => onOpenArtist(artist.id)}
						/>
					))}
				</div>
				{hasNextPage && (
					<LoadMoreSentinel
						sentinelRef={sentinelRef}
						loading={isFetchingNextPage}
					/>
				)}
			</>
		);
	}

	return (
		<>
			<div className="space-y-4 mb-8">
				<div className="flex flex-wrap items-center gap-3">
					<div style={{ width: 190 }}>
						<SelectDropdown
							value={settings.sort}
							options={ARTIST_SORTS}
							onChange={(sort) => update({ sort })}
							className={watchDropdownClass}
							ariaLabel="Sort artists by"
						/>
					</div>
					<button
						type="button"
						onClick={() => setGenresOpen((open) => !open)}
						aria-expanded={genresOpen}
						className={watchSmallButton}
					>
						{settings.genres.length > 0
							? `Genres (${settings.genres.length})`
							: "Genres"}
					</button>
					{settings.genres.length > 0 && (
						<button
							type="button"
							onClick={() => update({ genres: [] })}
							className={watchSmallButton}
						>
							<X className="w-4 h-4" />
							Clear genres
						</button>
					)}
				</div>
				{genresOpen && (
					<GenreChips
						options={options.data}
						selected={settings.genres}
						onChange={(genres) => update({ genres })}
					/>
				)}
			</div>
			{body}
		</>
	);
}

// Up to four album covers of a playlist in a square.
function PlaylistCover({ covers }: { covers: string[] }) {
	if (covers.length === 0)
		return (
			<span className="w-full h-full flex items-center justify-center bg-muted text-muted-foreground">
				<ListMusic className="w-1/3 h-1/3" />
			</span>
		);
	if (covers.length < 4)
		return (
			// eslint-disable-next-line @next/next/no-img-element -- album cover from Deezer
			<img
				src={covers[0]}
				alt=""
				loading="lazy"
				className="w-full h-full object-cover"
			/>
		);
	return (
		<span className="w-full h-full grid grid-cols-2">
			{covers.slice(0, 4).map((cover) => (
				// eslint-disable-next-line @next/next/no-img-element -- album cover from Deezer
				<img
					key={cover}
					src={cover}
					alt=""
					loading="lazy"
					className="w-full h-full object-cover"
				/>
			))}
		</span>
	);
}

export function playlistLength(
	playlist: Pick<PlaylistSummary, "trackCount" | "durationSeconds">,
): string {
	const songs = `${playlist.trackCount} ${playlist.trackCount === 1 ? "song" : "songs"}`;
	return playlist.durationSeconds > 0
		? `${songs}, ${formatDuration(playlist.durationSeconds)}`
		: songs;
}

function PlaylistTile({ playlist }: { playlist: PlaylistSummary }) {
	return (
		<Link
			href={`/watch/playlists/${playlist.id}`}
			className="watch-focus group flex-shrink-0 rounded-xl p-2 transition hover:bg-white/5"
			style={{ width: POSTER_CARD_WIDTH }}
		>
			<span
				className="block rounded-lg overflow-hidden"
				style={{ width: "100%", aspectRatio: "1 / 1" }}
			>
				<PlaylistCover covers={playlist.coverUrls} />
			</span>
			<span className="block mt-3 font-medium truncate">
				{playlist.name}
			</span>
			<span className="block text-sm text-muted-foreground truncate">
				{playlistLength(playlist)}
			</span>
		</Link>
	);
}

function PlaylistsTab({
	onTotal,
}: {
	onTotal: (total: number | null) => void;
}) {
	const query = useQuery({
		queryKey: [BROWSE_QUERY_KEY, "playlists"],
		queryFn: listPlaylists,
		staleTime: 30_000,
	});
	const own = query.data?.own ?? [];
	const shared = query.data?.shared ?? [];
	const total = query.data ? own.length + shared.length : null;
	useEffect(() => {
		onTotal(total);
	}, [onTotal, total]);

	if (query.isPending)
		return (
			<div className="flex justify-center py-24">
				<Loader2 className="w-12 h-12 animate-spin text-muted-foreground" />
			</div>
		);
	if (query.isError)
		return (
			<WatchEmptyState
				compact
				icon={ListMusic}
				title="The playlists could not be loaded"
				text="Check the connection and try again."
			/>
		);
	if (own.length + shared.length === 0)
		return (
			<WatchEmptyState
				compact
				icon={ListMusic}
				title="No playlists yet"
				text="Playlists made on the Music pages, and the ones other people share, show up here."
			/>
		);
	return (
		<div className="space-y-10">
			{[
				{ title: "Your playlists", items: own },
				{ title: "Shared with you", items: shared },
			]
				.filter((group) => group.items.length > 0)
				.map((group) => (
					<section key={group.title} aria-label={group.title}>
						<h2 className="text-xl font-semibold mb-4">
							{group.title}
						</h2>
						<div className="flex flex-wrap gap-4">
							{group.items.map((playlist) => (
								<PlaylistTile
									key={playlist.id}
									playlist={playlist}
								/>
							))}
						</div>
					</section>
				))}
		</div>
	);
}

const NOUNS: Record<MusicTab, { singular: string; plural: string }> = {
	albums: { singular: "album", plural: "albums" },
	artists: { singular: "artist", plural: "artists" },
	playlists: { singular: "playlist", plural: "playlists" },
};

export default function WatchMusic() {
	const router = useRouter();
	const pathname = usePathname();
	const searchParams = useSearchParams();
	const tab = tabOf(searchParams.get("tab"));
	const artistParam = Number(searchParams.get("artist"));
	const artistId =
		tab === "albums" && Number.isInteger(artistParam) && artistParam > 0
			? artistParam
			: null;
	const [total, setTotal] = useState<number | null>(null);
	const handleTotal = useCallback(
		(value: number | null) => setTotal(value),
		[],
	);

	const go = (next: MusicTab, artist: number | null = null) => {
		const params = new URLSearchParams();
		if (next !== "albums") params.set("tab", next);
		if (artist !== null) params.set("artist", String(artist));
		const query = params.toString();
		setTotal(null);
		router.push(query ? `${pathname}?${query}` : pathname);
	};

	// The banner already counts albums and artists, so only the playlists tab shows its count here.
	// The albums grid shows its own count once a filter or an artist narrows it.
	const count =
		tab === "playlists"
			? countLabel(total, NOUNS[tab].singular, NOUNS[tab].plural)
			: undefined;

	return (
		<div>
			<WatchBrowseBanner section="albums" title="Music" />
			<div style={{ padding: WATCH_CONTENT_PADDING }}>
				<div className="flex flex-wrap items-center gap-3 mb-6">
					<TabBar current={tab} onSelect={(next) => go(next)} />
					<div className="ml-auto flex flex-wrap items-center gap-3">
						<ShuffleButton
							scope="library"
							mediaType="music"
							label="Shuffle all music"
						/>
						{count && (
							<span className="text-sm text-muted-foreground tabular-nums">
								{count}
							</span>
						)}
					</div>
				</div>
				{tab === "albums" && (
					<AlbumsTab
						key={artistId ?? "all"}
						artistId={artistId}
						onClearArtist={() => go("albums")}
						onTotal={handleTotal}
					/>
				)}
				{tab === "artists" && (
					<ArtistsTab
						onOpenArtist={(id) => go("albums", id)}
						onTotal={handleTotal}
					/>
				)}
				{tab === "playlists" && <PlaylistsTab onTotal={handleTotal} />}
			</div>
		</div>
	);
}
