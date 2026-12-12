"use client";

import dynamic from "next/dynamic";
import { useRef, useState } from "react";
import {
	ChevronUp,
	Loader2,
	Pause,
	Play,
	SkipBack,
	SkipForward,
	X,
} from "lucide-react";
import {
	useMusicPlayer,
	useMusicProgress,
} from "@/components/player/MusicPlayerContext";

// The expanded view opens on request, so its code loads then.
const NowPlayingView = dynamic(
	() => import("@/components/music/NowPlayingView"),
	{
		ssr: false,
	},
);

// The music controls inside Watch mode, which covers the app wide player bar.
export default function WatchMusicStrip() {
	const player = useMusicPlayer();
	const { position, duration } = useMusicProgress();
	const stripRef = useRef<HTMLDivElement>(null);
	// Height of the strip while the now playing view is open above it.
	const [expandedAbove, setExpandedAbove] = useState<number | null>(null);
	const current = player.current;
	if (!current) return null;
	const percent =
		duration > 0 ? Math.min((position / duration) * 100, 100) : 0;
	const buttonClass =
		"watch-focus p-2 rounded-full hover:bg-accent transition cursor-pointer disabled:opacity-50";

	return (
		<>
			{expandedAbove !== null && (
				<NowPlayingView
					onClose={() => setExpandedAbove(null)}
					bottomOffset={expandedAbove}
					watch
				/>
			)}
			<div
				ref={stripRef}
				className="fixed bottom-0 left-0 right-0 z-40 bg-card text-card-foreground border-t-2 border-border shadow-2xl"
				style={{ paddingBottom: "var(--safe-bottom)" }}
				role="region"
				aria-label="Music player"
			>
				<div className="h-1 bg-muted">
					<div
						className="h-full bg-primary"
						style={{ width: `${percent}%` }}
					/>
				</div>
				<div
					className="flex items-center gap-3 py-2"
					style={{ paddingInline: "var(--watch-gutter)" }}
				>
					{current.artworkUrl ? (
						// eslint-disable-next-line @next/next/no-img-element -- album artwork from Deezer
						<img
							src={current.artworkUrl}
							alt=""
							className="w-12 h-12 rounded-md object-cover flex-shrink-0"
						/>
					) : null}
					<div className="flex-1 min-w-0">
						<p className="font-medium truncate">{current.title}</p>
						<p className="text-sm text-muted-foreground truncate">
							{player.error ?? current.artist ?? ""}
						</p>
					</div>
					<button
						type="button"
						onClick={player.previous}
						className={buttonClass}
						aria-label="Previous track"
					>
						<SkipBack className="w-5 h-5" />
					</button>
					<button
						type="button"
						onClick={player.toggle}
						className="watch-focus p-3 rounded-full bg-primary text-primary-foreground hover:opacity-90 transition cursor-pointer"
						aria-label={player.playing ? "Pause" : "Play"}
					>
						{player.loading ? (
							<Loader2 className="w-5 h-5 animate-spin" />
						) : player.playing ? (
							<Pause className="w-5 h-5" />
						) : (
							<Play className="w-5 h-5" />
						)}
					</button>
					<button
						type="button"
						onClick={player.next}
						disabled={player.index >= player.queue.length - 1}
						className={buttonClass}
						aria-label="Next track"
					>
						<SkipForward className="w-5 h-5" />
					</button>
					<button
						type="button"
						onClick={() =>
							setExpandedAbove((value) =>
								value === null
									? (stripRef.current?.offsetHeight ?? 0)
									: null,
							)
						}
						className={buttonClass}
						aria-label={
							expandedAbove !== null
								? "Close the now playing view"
								: "Show lyrics and details"
						}
						aria-expanded={expandedAbove !== null}
					>
						<ChevronUp
							className="w-5 h-5"
							style={{
								transform:
									expandedAbove !== null
										? "rotate(180deg)"
										: undefined,
							}}
						/>
					</button>
					<button
						type="button"
						onClick={player.close}
						className={buttonClass}
						aria-label="Stop music"
					>
						<X className="w-5 h-5" />
					</button>
				</div>
			</div>
		</>
	);
}
