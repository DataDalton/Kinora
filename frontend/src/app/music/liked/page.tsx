"use client";

import { useState } from "react";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import TrackListPage from "@/components/music/TrackListPage";
import { CoverCollage } from "@/components/music/MusicNav";
import { LikeButton } from "@/components/music/Listening";
import { posterGridStyle } from "@/lib/pageLayout";
import {
	getLikedAlbums,
	getLikedTracks,
	MUSIC_LIBRARY_KEY,
} from "@/lib/api/musicLibrary";

const PAGE_SIZE = 100;

// The songs and albums this profile liked.
export default function LikedPage() {
	const [page, setPage] = useState(1);
	const tracks = useQuery({
		queryKey: [MUSIC_LIBRARY_KEY, "liked-tracks", page],
		queryFn: () => getLikedTracks(page, PAGE_SIZE),
	});
	const albums = useQuery({
		queryKey: [MUSIC_LIBRARY_KEY, "liked-albums"],
		queryFn: getLikedAlbums,
	});
	const total = tracks.data?.total ?? 0;
	const pages = Math.max(Math.ceil(total / PAGE_SIZE), 1);
	const likedAlbums = albums.data ?? [];

	return (
		<TrackListPage
			title="Liked"
			description="Songs and albums this profile liked"
			tracks={tracks.data?.tracks ?? []}
			loading={tracks.isLoading}
			error={tracks.error}
			emptyText="No liked songs yet. Tap the heart on a song to keep it here."
		>
			{likedAlbums.length > 0 && (
				<section aria-label="Liked albums" className="space-y-3">
					<h2 className="text-xl font-bold">Albums</h2>
					<div className="grid gap-4" style={posterGridStyle}>
						{likedAlbums.map((album) => (
							<div
								key={album.id}
								className="bg-card text-card-foreground rounded-lg shadow border-2 border-border overflow-hidden"
							>
								<Link href={`/music/album/${album.id}`}>
									<CoverCollage
										urls={[
											album.coverXlUrl ??
												album.coverUrl ??
												"",
										]}
										label={album.title}
									/>
								</Link>
								<div className="p-3 flex items-center gap-2">
									<div className="flex-1 min-w-0">
										<Link
											href={`/music/album/${album.id}`}
											className="block font-semibold text-sm truncate hover:underline"
										>
											{album.title}
										</Link>
										<p className="text-xs text-muted-foreground truncate">
											{album.artistName}
										</p>
									</div>
									<LikeButton
										mediaType="album"
										id={album.id}
										title={album.title}
										liked
									/>
								</div>
							</div>
						))}
					</div>
					<h2 className="text-xl font-bold pt-4">Songs</h2>
				</section>
			)}
			{pages > 1 && (
				<div className="flex items-center gap-2">
					<button
						type="button"
						onClick={() =>
							setPage((value) => Math.max(value - 1, 1))
						}
						disabled={page === 1}
						className="px-4 py-2 bg-card border border-border text-foreground rounded-lg disabled:opacity-50 hover:bg-accent transition cursor-pointer"
					>
						Previous
					</button>
					<span className="px-4 py-2 text-muted-foreground">
						Page {page} of {pages}
					</span>
					<button
						type="button"
						onClick={() => setPage((value) => value + 1)}
						disabled={page >= pages}
						className="px-4 py-2 bg-card border border-border text-foreground rounded-lg disabled:opacity-50 hover:bg-accent transition cursor-pointer"
					>
						Next
					</button>
				</div>
			)}
		</TrackListPage>
	);
}
