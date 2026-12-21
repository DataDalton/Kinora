"use client";

import {
	memo,
	useEffect,
	useRef,
	useState,
	type CSSProperties,
	type DragEvent,
	type KeyboardEvent,
} from "react";
import Link from "next/link";
import {
	ArrowDown,
	ArrowUp,
	GripVertical,
	Music2,
	Pause,
	Play,
	Trash2,
} from "lucide-react";
import { useMusicPlayer } from "@/components/player/MusicPlayerContext";
import { formatClock } from "@/lib/format";
import { playableQueue, type TrackCard } from "@/lib/api/musicLibrary";
import { LikeButton, playCountLabel, RatingStars } from "./Listening";
import { MusicItemMenu } from "./MusicActions";

const ICON_BUTTON_CLASS =
	"p-2 rounded-full hover:bg-muted transition cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed";

// A list with one entry moved from one index to another.
export function movedEntries<T>(entries: T[], from: number, to: number): T[] {
	const next = [...entries];
	const [moved] = next.splice(from, 1);
	next.splice(to, 0, moved);
	return next;
}

interface TrackListProps {
	tracks: TrackCard[];
	// Accessible name of the list, such as the playlist's name.
	label: string;
	canPlay?: boolean;
	// Moves a row. Rows can then be dragged, and Alt with the arrow keys or the move
	// buttons move the focused row.
	onMove?: (fromIndex: number, toIndex: number) => void;
	onRemove?: (index: number) => void;
	// Shows the track's position in its album instead of its position in the list.
	albumNumbers?: boolean;
	emptyText?: string;
}

// What the rows of a list call. The object never changes, so a row renders again only when its
// own track or state does.
interface RowHandlers {
	play: (track: TrackCard) => void;
	move: (fromIndex: number, toIndex: number) => void;
	remove: (index: number) => void;
	rowKey: (event: KeyboardEvent<HTMLLIElement>, index: number) => void;
	dragStart: (event: DragEvent<HTMLLIElement>, index: number) => void;
	dragOver: (event: DragEvent<HTMLLIElement>, index: number) => void;
	drop: (event: DragEvent<HTMLLIElement>, index: number) => void;
	dragEnd: () => void;
}

// A row off screen is neither laid out nor painted. It stays in the page, so dragging, keyboard
// focus and finding text work on the whole list.
const OFFSCREEN_ROW_STYLE: CSSProperties = {
	contentVisibility: "auto",
	containIntrinsicSize: "auto none auto 57px",
};

const TrackRow = memo(function TrackRow({
	track,
	index,
	number,
	canPlay,
	isCurrent,
	isPlaying,
	isLast,
	isDragged,
	isDropTarget,
	movable,
	removable,
	handlers,
}: {
	track: TrackCard;
	index: number;
	number: number;
	canPlay: boolean;
	isCurrent: boolean;
	isPlaying: boolean;
	isLast: boolean;
	isDragged: boolean;
	isDropTarget: boolean;
	movable: boolean;
	removable: boolean;
	handlers: RowHandlers;
}) {
	return (
		<li
			aria-label={track.title}
			style={OFFSCREEN_ROW_STYLE}
			tabIndex={movable ? 0 : undefined}
			onKeyDown={(event) => handlers.rowKey(event, index)}
			className={`flex items-center gap-2 px-3 py-2 transition focus:outline-none focus:bg-accent ${
				isCurrent ? "bg-primary/10" : "hover:bg-accent/30"
			} ${isDropTarget ? "ring-2 ring-primary/50" : ""} ${isDragged ? "opacity-50" : ""}`}
			{...(movable
				? {
						draggable: true,
						onDragStart: (event: DragEvent<HTMLLIElement>) =>
							handlers.dragStart(event, index),
						onDragOver: (event: DragEvent<HTMLLIElement>) =>
							handlers.dragOver(event, index),
						onDrop: (event: DragEvent<HTMLLIElement>) =>
							handlers.drop(event, index),
						onDragEnd: handlers.dragEnd,
					}
				: {})}
		>
			{movable && (
				<GripVertical
					className="hidden md:block w-4 h-4 text-muted-foreground flex-shrink-0"
					style={{ cursor: "grab" }}
					aria-hidden="true"
				/>
			)}
			<span className="hidden md:block w-8 text-right text-sm text-muted-foreground font-mono flex-shrink-0">
				{number}
			</span>
			{canPlay && (
				<button
					type="button"
					onClick={() => handlers.play(track)}
					disabled={!track.hasFile}
					aria-label={
						isPlaying
							? `Pause ${track.title}`
							: `Play ${track.title}`
					}
					className={`p-2 rounded-full transition cursor-pointer flex-shrink-0 disabled:opacity-50 disabled:cursor-not-allowed ${
						isPlaying
							? "bg-primary text-primary-foreground"
							: "bg-primary/20 text-primary hover:bg-primary hover:text-primary-foreground"
					}`}
				>
					{isPlaying ? (
						<Pause className="w-4 h-4" />
					) : (
						<Play className="w-4 h-4" />
					)}
				</button>
			)}
			{track.coverUrl ? (
				// eslint-disable-next-line @next/next/no-img-element -- Covers come from several hosts, some outside images.remotePatterns.
				<img
					src={track.coverUrl}
					alt=""
					loading="lazy"
					decoding="async"
					className="w-10 h-10 rounded object-cover flex-shrink-0"
				/>
			) : (
				<div className="w-10 h-10 rounded bg-muted flex items-center justify-center flex-shrink-0">
					<Music2 className="w-5 h-5 text-muted-foreground" />
				</div>
			)}
			<div className="flex-1 min-w-0">
				<div className="flex items-center gap-1.5">
					<span className="font-medium truncate">{track.title}</span>
					{track.explicit && (
						<span className="px-1.5 py-0.5 text-xs rounded bg-red-500/20 text-red-400 border border-red-500/50 font-bold shrink-0">
							E
						</span>
					)}
				</div>
				<p className="text-xs text-muted-foreground truncate">
					{track.artistId ? (
						<Link
							href={`/music/artist/${track.artistId}`}
							className="hover:underline"
						>
							{track.artistName}
						</Link>
					) : (
						track.artistName
					)}
					{track.albumTitle && (
						<>
							{" · "}
							{track.albumId ? (
								<Link
									href={`/music/album/${track.albumId}`}
									className="hover:underline"
								>
									{track.albumTitle}
								</Link>
							) : (
								track.albumTitle
							)}
						</>
					)}
				</p>
			</div>
			{canPlay && (
				<>
					<div className="hidden md:flex items-center">
						<RatingStars
							mediaType="track"
							id={track.id}
							title={track.title}
							rating={track.rating}
						/>
					</div>
					<span
						className="hidden md:block w-20 text-right text-xs text-muted-foreground"
						title={
							track.lastPlayedAt
								? `Last played ${new Date(track.lastPlayedAt).toLocaleDateString()}`
								: "Not played yet"
						}
					>
						{playCountLabel(track.playCount ?? 0)}
					</span>
					<LikeButton
						mediaType="track"
						id={track.id}
						title={track.title}
						liked={track.liked}
					/>
				</>
			)}
			<span className="hidden sm:flex justify-end w-12 text-sm text-muted-foreground font-mono flex-shrink-0">
				{formatClock(track.durationSeconds ?? 0, "--:--")}
			</span>
			{movable && (
				<div className="hidden md:flex items-center">
					<button
						type="button"
						onClick={() => handlers.move(index, index - 1)}
						disabled={index === 0}
						aria-label={`Move ${track.title} up`}
						className={ICON_BUTTON_CLASS}
					>
						<ArrowUp className="w-4 h-4" />
					</button>
					<button
						type="button"
						onClick={() => handlers.move(index, index + 1)}
						disabled={isLast}
						aria-label={`Move ${track.title} down`}
						className={ICON_BUTTON_CLASS}
					>
						<ArrowDown className="w-4 h-4" />
					</button>
				</div>
			)}
			{removable && (
				<button
					type="button"
					onClick={() => handlers.remove(index)}
					aria-label={`Remove ${track.title}`}
					title="Remove from playlist"
					className={`${ICON_BUTTON_CLASS} text-destructive`}
				>
					<Trash2 className="w-4 h-4" />
				</button>
			)}
			<MusicItemMenu
				canPlay={canPlay}
				item={{
					kind: "track",
					id: track.id,
					title: track.title,
					albumId: track.albumId,
					artistId: track.artistId,
				}}
			/>
		</li>
	);
});

// The tracks of a playlist, mix or listening view with play, like, rating, play count and
// the track menu on every row. Playing a row queues the playable tracks of the list.
export default function TrackList({
	tracks,
	label,
	canPlay = true,
	onMove,
	onRemove,
	albumNumbers = false,
	emptyText = "No songs here yet.",
}: TrackListProps) {
	const player = useMusicPlayer();
	const [dragFrom, setDragFrom] = useState<number | null>(null);
	const [dropAt, setDropAt] = useState<number | null>(null);

	// The list, player and callbacks of the latest render, read when a row is used.
	const latest = { tracks, player, onMove, onRemove, dragFrom };
	const latestRef = useRef(latest);
	useEffect(() => {
		latestRef.current = latest;
	});
	const [handlers] = useState<RowHandlers>(() => ({
		play: (track) => {
			const { player: current, tracks: list } = latestRef.current;
			if (current.current?.id === track.id) {
				current.toggle();
				return;
			}
			const queue = playableQueue(list);
			const at = queue.findIndex((entry) => entry.id === track.id);
			current.playQueue(queue, Math.max(at, 0));
		},
		move: (fromIndex, toIndex) =>
			latestRef.current.onMove?.(fromIndex, toIndex),
		remove: (index) => latestRef.current.onRemove?.(index),
		rowKey: (event, index) => {
			const { onMove: move, tracks: list } = latestRef.current;
			if (!move || !event.altKey) return;
			if (event.key === "ArrowUp" && index > 0) {
				event.preventDefault();
				move(index, index - 1);
			} else if (event.key === "ArrowDown" && index < list.length - 1) {
				event.preventDefault();
				move(index, index + 1);
			}
		},
		dragStart: (event, index) => {
			setDragFrom(index);
			event.dataTransfer.effectAllowed = "move";
			event.dataTransfer.setData("text/plain", String(index));
		},
		dragOver: (event, index) => {
			event.preventDefault();
			event.dataTransfer.dropEffect = "move";
			setDropAt(index);
		},
		drop: (event, index) => {
			event.preventDefault();
			const from =
				latestRef.current.dragFrom ??
				Number(event.dataTransfer.getData("text/plain"));
			setDragFrom(null);
			setDropAt(null);
			if (Number.isInteger(from) && from !== index)
				latestRef.current.onMove?.(from, index);
		},
		dragEnd: () => {
			setDragFrom(null);
			setDropAt(null);
		},
	}));

	if (tracks.length === 0) {
		return (
			<div className="text-center py-12">
				<Music2 className="w-12 h-12 mx-auto mb-3 text-muted-foreground opacity-50" />
				<p className="text-muted-foreground">{emptyText}</p>
			</div>
		);
	}

	return (
		<ol className="divide-y divide-border" aria-label={label}>
			{tracks.map((track, index) => {
				const isCurrent = player.current?.id === track.id;
				return (
					<TrackRow
						key={`${track.id}-${index}`}
						track={track}
						index={index}
						number={
							albumNumbers
								? (track.trackPosition ?? index + 1)
								: index + 1
						}
						canPlay={canPlay}
						isCurrent={isCurrent}
						isPlaying={isCurrent && player.playing}
						isLast={index === tracks.length - 1}
						isDragged={dragFrom === index}
						isDropTarget={dropAt === index && dragFrom !== index}
						movable={onMove !== undefined}
						removable={onRemove !== undefined}
						handlers={handlers}
					/>
				);
			})}
		</ol>
	);
}
