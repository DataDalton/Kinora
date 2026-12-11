"use client";

import { Radio, Loader2 } from "lucide-react";
import { usePermissions } from "@/contexts/PermissionContext";
import type { ListeningState } from "@/lib/api/musicLibrary";
import {
	LikeButton,
	playCountLabel,
	RatingStars,
	useListening,
} from "./Listening";
import { MusicItemMenu, useStartRadio } from "./MusicActions";

const EMPTY: ListeningState = {
	liked: false,
	rating: null,
	playCount: 0,
	lastPlayedAt: null,
};

// The profile's like, rating and plays of an album, artist or track page, with its menu.
// Nothing shows without permission to play music.
export function ListeningPanel({
	kind,
	id,
	title,
	albumId,
	artistId,
	variant = "library",
}: {
	kind: "album" | "track" | "artist";
	id: number;
	title: string;
	albumId?: number | null;
	artistId?: number | null;
	variant?: "library" | "watch";
}) {
	const { hasPermission } = usePermissions();
	const canPlay = hasPermission("music.play");
	const listening = useListening(
		kind === "track" ? [id] : [],
		kind === "album" ? [id] : [],
		canPlay && kind !== "artist",
	);
	const radio = useStartRadio();
	if (!canPlay) return null;
	const state =
		(kind === "track"
			? listening.tracks[String(id)]
			: kind === "album"
				? listening.albums[String(id)]
				: undefined) ?? EMPTY;
	const watch = variant === "watch";
	const focus = watch ? "watch-focus " : "";
	const buttonClass = `${focus}p-2 rounded-full hover:bg-muted transition cursor-pointer disabled:opacity-50`;

	return (
		<div
			className="flex flex-wrap items-center gap-2"
			aria-label={`Your listening of ${title}`}
			role="group"
		>
			{kind !== "artist" && (
				<>
					<LikeButton
						key={`like-${id}-${state.liked}`}
						mediaType={kind}
						id={id}
						title={title}
						liked={state.liked}
						className={buttonClass}
						iconClassName="w-5 h-5"
					/>
					<RatingStars
						key={`rating-${id}-${state.rating}`}
						mediaType={kind}
						id={id}
						title={title}
						rating={state.rating}
						size="w-5 h-5"
					/>
					{kind === "track" && (
						<span className="text-sm text-muted-foreground">
							{playCountLabel(state.playCount)}
						</span>
					)}
				</>
			)}
			{(kind === "artist" || kind === "track") && (
				<button
					type="button"
					onClick={() =>
						void radio.start(
							kind === "artist"
								? { artistId: id }
								: { trackId: id },
						)
					}
					disabled={radio.starting}
					className={`${focus}flex items-center gap-2 px-3 py-2 rounded-lg bg-muted hover:bg-accent transition text-sm font-medium cursor-pointer disabled:opacity-50`}
				>
					{radio.starting ? (
						<Loader2 className="w-4 h-4 animate-spin" />
					) : (
						<Radio className="w-4 h-4" />
					)}
					{kind === "artist" ? "Artist radio" : "Song radio"}
				</button>
			)}
			<MusicItemMenu
				item={
					kind === "track"
						? { kind, id, title, albumId, artistId }
						: kind === "album"
							? { kind, id, title, artistId }
							: { kind, id, title }
				}
				buttonClassName={buttonClass}
				iconClassName="w-5 h-5"
			/>
			{radio.error && (
				<p role="alert" className="w-full text-sm text-destructive">
					{radio.error}
				</p>
			)}
		</div>
	);
}

// Like, play count and menu of one row in an album's track table.
export function TrackRowListening({
	trackId,
	title,
	albumId,
	artistId,
	state,
}: {
	trackId: number;
	title: string;
	albumId?: number | null;
	artistId?: number | null;
	state: ListeningState | undefined;
}) {
	const current = state ?? EMPTY;
	return (
		<div className="flex items-center justify-center gap-1">
			<LikeButton
				key={`like-${trackId}-${current.liked}`}
				mediaType="track"
				id={trackId}
				title={title}
				liked={current.liked}
			/>
			<span
				className="hidden md:block text-xs text-muted-foreground whitespace-nowrap"
				title={
					current.lastPlayedAt
						? `Last played ${new Date(current.lastPlayedAt).toLocaleDateString()}`
						: "Not played yet"
				}
			>
				{playCountLabel(current.playCount)}
			</span>
			<MusicItemMenu
				item={{ kind: "track", id: trackId, title, albumId, artistId }}
			/>
		</div>
	);
}
