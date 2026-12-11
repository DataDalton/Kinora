"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, ListMusic, Loader2, Play, Shuffle } from "lucide-react";
import { useMusicPlayer } from "@/components/player/MusicPlayerContext";
import {
	getPlaylist,
	musicTrackFromCard,
	playlistTracks,
	type TrackCard,
} from "@/lib/api/musicLibrary";
import { BROWSE_QUERY_KEY } from "@/lib/api/watchBrowse";
import { formatTimecode } from "@/lib/playback/time";
import { playlistLength } from "./WatchMusic";
import {
	WATCH_PAGE_PADDING,
	WatchEmptyState,
	watchPrimaryButton,
	watchSecondaryButton,
	watchSmallButton,
} from "./WatchPageParts";

// One playlist in Watch mode, its songs in order, with play, shuffle and play from any song.

function shuffled<T>(items: T[]): T[] {
	const copy = [...items];
	for (let index = copy.length - 1; index > 0; index--) {
		const swap = Math.floor(Math.random() * (index + 1));
		[copy[index], copy[swap]] = [copy[swap], copy[index]];
	}
	return copy;
}

function BackLink() {
	return (
		<Link href="/watch/music?tab=playlists" className={watchSmallButton}>
			<ArrowLeft className="w-4 h-4" />
			Playlists
		</Link>
	);
}

export default function WatchPlaylist({ id }: { id: number }) {
	const musicPlayer = useMusicPlayer();
	const query = useQuery({
		queryKey: [BROWSE_QUERY_KEY, "playlist", id],
		queryFn: () => getPlaylist(id),
		staleTime: 30_000,
	});

	if (query.isPending)
		return (
			<div
				className="flex justify-center"
				style={{ padding: "160px 16px" }}
			>
				<Loader2 className="w-12 h-12 animate-spin text-muted-foreground" />
			</div>
		);
	if (query.isError)
		return (
			<div style={{ padding: WATCH_PAGE_PADDING }}>
				<WatchEmptyState
					icon={ListMusic}
					title="This playlist is not available"
					text="It may have been deleted or is no longer shared."
				>
					<BackLink />
				</WatchEmptyState>
			</div>
		);

	const playlist = query.data;
	const tracks: TrackCard[] = playlistTracks(playlist);
	const playable = tracks.filter((track) => track.hasFile);
	const queue = playable.map(musicTrackFromCard);
	const cover = playlist.coverUrls[0] ?? null;

	const playFrom = (track: TrackCard) => {
		const index = queue.findIndex((entry) => entry.id === track.id);
		musicPlayer.playQueue(queue, Math.max(index, 0));
	};

	return (
		<div style={{ padding: WATCH_PAGE_PADDING }}>
			<div className="mb-6">
				<BackLink />
			</div>
			<header className="flex flex-wrap items-end gap-6 mb-10">
				<span
					className="rounded-xl overflow-hidden bg-muted flex items-center justify-center flex-shrink-0"
					style={{ width: 180, height: 180 }}
				>
					{cover ? (
						// eslint-disable-next-line @next/next/no-img-element -- album cover from Deezer
						<img
							src={cover}
							alt=""
							className="w-full h-full object-cover"
						/>
					) : (
						<ListMusic className="w-16 h-16 text-muted-foreground" />
					)}
				</span>
				<div className="min-w-0 space-y-3">
					<h1
						className="font-bold"
						style={{ fontSize: "clamp(1.75rem, 3vw, 2.75rem)" }}
					>
						{playlist.name}
					</h1>
					{playlist.description && (
						<p
							className="text-lg text-muted-foreground"
							style={{ maxWidth: 760 }}
						>
							{playlist.description}
						</p>
					)}
					<p className="text-muted-foreground">
						{playlistLength(playlist)}
						{!playlist.isOwner &&
							` from ${playlist.owner.profileName ?? playlist.owner.username}`}
					</p>
					{queue.length > 0 && (
						<div className="flex flex-wrap gap-3">
							<button
								type="button"
								onClick={() => musicPlayer.playQueue(queue, 0)}
								className={watchPrimaryButton}
								data-spatial-default
							>
								<Play className="w-5 h-5" />
								Play
							</button>
							<button
								type="button"
								onClick={() =>
									musicPlayer.playQueue(shuffled(queue), 0)
								}
								className={watchSecondaryButton}
							>
								<Shuffle className="w-5 h-5" />
								Shuffle
							</button>
						</div>
					)}
				</div>
			</header>
			{tracks.length === 0 ? (
				<WatchEmptyState
					compact
					icon={ListMusic}
					title="No songs yet"
					text="Songs added to this playlist on the Music pages show up here."
				/>
			) : (
				<ol className="space-y-1" aria-label="Songs">
					{tracks.map((track, index) => {
						const current = musicPlayer.current?.id === track.id;
						return (
							<li key={`${track.id}-${index}`}>
								<button
									type="button"
									onClick={() => playFrom(track)}
									disabled={!track.hasFile}
									className={`watch-focus w-full flex items-center gap-4 px-4 py-3 rounded-lg text-left transition cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed ${
										current
											? "bg-primary/20"
											: "hover:bg-accent"
									}`}
									aria-label={`Play ${track.title}`}
								>
									<span className="w-8 text-right text-muted-foreground tabular-nums">
										{index + 1}
									</span>
									<span className="flex-1 min-w-0">
										<span className="block font-medium truncate">
											{track.title}
											{track.explicit && (
												<span className="ml-2 px-1.5 py-0.5 rounded text-xs font-semibold bg-muted text-muted-foreground">
													E
												</span>
											)}
										</span>
										<span className="block text-sm text-muted-foreground truncate">
											{[
												track.artistName,
												track.albumTitle,
											]
												.filter(Boolean)
												.join(", ")}
										</span>
									</span>
									<span className="text-sm text-muted-foreground tabular-nums">
										{track.durationSeconds
											? formatTimecode(
													track.durationSeconds,
												)
											: ""}
									</span>
									<Play className="w-5 h-5 text-primary flex-shrink-0" />
								</button>
							</li>
						);
					})}
				</ol>
			)}
		</div>
	);
}
