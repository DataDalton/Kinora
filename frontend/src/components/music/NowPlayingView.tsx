"use client";

import { useEffect, useRef } from "react";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { ChevronDown, Loader2, Music2 } from "lucide-react";
import { useModalDismiss } from "@/hooks/useModalDismiss";
import {
	useMusicPlayer,
	useMusicProgress,
} from "@/components/player/MusicPlayerContext";
import {
	getLyrics,
	MUSIC_LIBRARY_KEY,
	type LyricsLine,
} from "@/lib/api/musicLibrary";
import { MusicOptionsRow } from "@/components/player/MusicOptionsMenu";
import { ListeningPanel } from "./ItemListening";
import ReplayGainSetting from "./ReplayGainSetting";

// A synced line counts as sung this many seconds before its time, so the highlight does not
// trail the voice by one progress event.
const LYRICS_LEAD_SECONDS = 0.25;

// The index of the line sung at a position, or -1 before the first line.
export function activeLyricsLine(
	lines: LyricsLine[],
	position: number,
): number {
	let active = -1;
	for (let index = 0; index < lines.length; index++) {
		const time = lines[index].time;
		if (time === null) continue;
		if (time <= position + LYRICS_LEAD_SECONDS) active = index;
		else break;
	}
	return active;
}

// The lyrics of the playing track. Synced lyrics highlight the line being sung, keep it in
// view, and seek to a line when it is chosen.
export function LyricsView({
	trackId,
	watch = false,
}: {
	trackId: number;
	watch?: boolean;
}) {
	const player = useMusicPlayer();
	const { position } = useMusicProgress();
	const listRef = useRef<HTMLOListElement>(null);
	const { data, isLoading } = useQuery({
		queryKey: [MUSIC_LIBRARY_KEY, "lyrics", trackId],
		queryFn: () => getLyrics(trackId),
		staleTime: 10 * 60 * 1000,
	});
	const lines = data?.lines ?? [];
	const synced = Boolean(data?.synced);
	const active = synced ? activeLyricsLine(lines, position) : -1;

	useEffect(() => {
		if (active < 0) return;
		const list = listRef.current;
		const line = list?.children[active] as HTMLElement | undefined;
		if (!list || !line) return;
		const target =
			line.offsetTop - list.clientHeight / 2 + line.clientHeight / 2;
		if (typeof list.scrollTo === "function")
			list.scrollTo({ top: Math.max(target, 0), behavior: "smooth" });
	}, [active]);

	if (isLoading)
		return (
			<div className="flex justify-center py-8">
				<Loader2 className="w-6 h-6 animate-spin text-muted-foreground" />
			</div>
		);
	if (lines.length === 0)
		return (
			<p className="text-muted-foreground py-8 text-center">
				No lyrics for this song.
			</p>
		);
	return (
		<ol
			ref={listRef}
			aria-label="Lyrics"
			className="relative flex-1 space-y-2 overflow-y-auto py-4"
			style={{ maxHeight: "100%" }}
		>
			{lines.map((line, index) => {
				const current = index === active;
				const text = line.text || " ";
				if (!synced || line.time === null)
					return (
						<li key={index} className="text-lg">
							{text}
						</li>
					);
				return (
					<li key={index}>
						<button
							type="button"
							onClick={() => player.seek(line.time as number)}
							aria-current={current ? "true" : undefined}
							className={`${watch ? "watch-focus " : ""}w-full text-left rounded-lg px-2 py-1 transition cursor-pointer hover:bg-accent/30 ${
								current
									? "text-2xl font-bold text-primary"
									: "text-xl font-semibold text-muted-foreground"
							}`}
						>
							{text}
						</button>
					</li>
				);
			})}
		</ol>
	);
}

// The expanded view of the music bar with the large cover, the profile's like and rating,
// links to the album and artist, and the lyrics. Escape or the close button closes it.
export default function NowPlayingView({
	onClose,
	bottomOffset,
	className = "",
	watch = false,
}: {
	onClose: () => void;
	// Room left below for the bar, as pixels or as a CSS length.
	bottomOffset: number | string;
	className?: string;
	watch?: boolean;
}) {
	const player = useMusicPlayer();
	const current = player.current;
	useModalDismiss({ onClose });
	const closeRef = useRef<HTMLButtonElement>(null);
	useEffect(() => {
		closeRef.current?.focus();
	}, []);
	if (!current) return null;
	const focus = watch ? "watch-focus " : "";
	const bottom =
		typeof bottomOffset === "number" ? `${bottomOffset}px` : bottomOffset;

	return (
		<div
			role="dialog"
			aria-label="Now playing"
			className={`fixed top-0 left-0 right-0 z-40 bg-card text-card-foreground border-b-2 border-border shadow-2xl flex flex-col ${className}`}
			style={{ bottom }}
		>
			<div className="flex items-center gap-2 px-4 py-3 border-b border-border">
				<p className="flex-1 text-sm font-medium text-muted-foreground">
					Now playing
				</p>
				<button
					ref={closeRef}
					type="button"
					onClick={onClose}
					aria-label="Close the now playing view"
					title="Close"
					className={`${focus}p-2 rounded-full hover:bg-muted transition cursor-pointer`}
				>
					<ChevronDown className="w-5 h-5" />
				</button>
			</div>
			<div
				className="now-playing-body flex-1 flex flex-col md:flex-row gap-6 p-6"
				style={{ minHeight: 0 }}
			>
				<div
					className="flex flex-col items-center gap-4 flex-shrink-0"
					style={{ width: "min(100%, 20rem)", marginInline: "auto" }}
				>
					{current.artworkUrl ? (
						// eslint-disable-next-line @next/next/no-img-element -- Artwork comes from several hosts, some outside images.remotePatterns.
						<img
							src={current.artworkUrl}
							alt=""
							className="rounded-lg object-cover shadow-2xl"
							style={{
								width: "min(20rem, 40vh)",
								height: "min(20rem, 40vh)",
							}}
						/>
					) : (
						<div
							className="rounded-lg bg-muted flex items-center justify-center"
							style={{
								width: "min(20rem, 40vh)",
								height: "min(20rem, 40vh)",
							}}
						>
							<Music2 className="w-16 h-16 text-muted-foreground" />
						</div>
					)}
					<div className="w-full min-w-0 text-center">
						<h2 className="text-2xl font-bold truncate">
							{current.title}
						</h2>
						<p className="text-muted-foreground truncate">
							{current.artistId && !watch ? (
								<Link
									href={`/music/artist/${current.artistId}`}
									onClick={onClose}
									className={`${focus}hover:underline`}
								>
									{current.artist}
								</Link>
							) : (
								current.artist
							)}
						</p>
						{current.album && (
							<p className="text-sm text-muted-foreground truncate">
								{current.albumId ? (
									<Link
										href={
											watch
												? `/watch/album/${current.albumId}`
												: `/music/album/${current.albumId}`
										}
										onClick={onClose}
										className={`${focus}hover:underline`}
									>
										{current.album}
									</Link>
								) : (
									current.album
								)}
							</p>
						)}
					</div>
					<MusicOptionsRow
						focusClass={focus}
						bottomOffset={`calc(${bottom} + 8px)`}
					/>
					<ListeningPanel
						key={current.id}
						kind="track"
						id={current.id}
						title={current.title}
						albumId={current.albumId}
						artistId={current.artistId}
						variant={watch ? "watch" : "library"}
					/>
					<div className="w-full hidden md:block">
						<ReplayGainSetting framed={false} />
					</div>
				</div>
				<div
					className="now-playing-lyrics flex-1 min-w-0 flex flex-col"
					style={{ minHeight: 0 }}
				>
					<LyricsView
						key={current.id}
						trackId={current.id}
						watch={watch}
					/>
				</div>
			</div>
		</div>
	);
}
