"use client";

import dynamic from "next/dynamic";
import { useState } from "react";
import {
	ChevronUp,
	ListMusic,
	Loader2,
	Moon,
	Music2,
	Shuffle,
	SkipBack,
	SkipForward,
	SlidersHorizontal,
	Volume1,
	Volume2,
	VolumeX,
	X,
} from "lucide-react";
import PlayPauseIcon from "./PlayPauseIcon";
import PlayOnButton from "@/components/remote/PlayOnButton";
import { useSidebar } from "@/contexts/SidebarContext";
import { useVolumeSetting, volumeStore } from "@/lib/playback/volumeStore";
import { formatTimecode } from "@/lib/playback/time";
import { useMusicPlayer, useMusicProgress } from "./MusicPlayerContext";
import { useMusicOptions } from "./musicOptions";
import SeekBar from "./SeekBar";
import { musicOptionsActive, nextRepeat, RepeatIcon } from "./MusicOptionsMenu";

// The options menu opens on request, so its code loads then.
const MusicOptionsMenu = dynamic(() => import("./MusicOptionsMenu"), {
	ssr: false,
});

const REPEAT_TITLES = {
	off: "Repeat is off",
	all: "Repeating the queue",
	one: "Repeating this track",
} as const;

// The expanded view opens on request, so its code loads then.
const NowPlayingView = dynamic(
	() => import("@/components/music/NowPlayingView"),
	{
		ssr: false,
	},
);

const BUTTON_CLASS =
	"p-2 rounded-full hover:bg-muted transition cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed";

// Bottom bar for the music queue. It stays in place across page navigation and leaves
// room below the page content so nothing is hidden behind it.
export default function MusicPlayerBar() {
	const player = useMusicPlayer();
	const { position, duration } = useMusicProgress();
	const { collapsed } = useSidebar();
	const { volume, muted } = useVolumeSetting();
	const options = useMusicOptions();
	// The expanded view with the large cover, likes and lyrics.
	const [expanded, setExpanded] = useState(false);
	const [optionsOpen, setOptionsOpen] = useState(false);
	const { current } = player;
	if (!current) return null;

	const VolumeIcon =
		muted || volume === 0 ? VolumeX : volume < 0.5 ? Volume1 : Volume2;
	const hasNext =
		player.index < player.queue.length - 1 ||
		(options.repeat === "all" && player.queue.length > 0);

	return (
		<>
			<div className="h-20" aria-hidden="true" />
			<div
				role="region"
				aria-label="Music player"
				className={`fixed bottom-0 left-0 right-0 z-40 h-20 bg-card text-card-foreground border-t-2 border-border shadow-2xl transition-all duration-300 ${collapsed ? "md:ml-20" : "md:ml-64"}`}
				style={{
					bottom: "var(--tabbar)",
					height: "calc(5rem + var(--below-bars))",
					paddingBottom: "var(--below-bars)",
				}}
			>
				<div className="h-full flex flex-col px-4">
					<div className="flex items-center gap-2">
						<span className="hidden md:block text-xs text-muted-foreground font-mono w-12 text-right">
							{formatTimecode(position)}
						</span>
						<div className="flex-1 min-w-0">
							<SeekBar
								currentTime={position}
								duration={duration}
								bufferedEnd={0}
								onSeek={player.seek}
							/>
						</div>
						<span className="hidden md:block text-xs text-muted-foreground font-mono w-12">
							{formatTimecode(duration)}
						</span>
					</div>
					<div className="flex-1 flex items-center gap-3 min-w-0">
						{current.artworkUrl ? (
							// eslint-disable-next-line @next/next/no-img-element -- Artwork comes from several hosts, some outside images.remotePatterns.
							<img
								src={current.artworkUrl}
								alt=""
								className="w-10 h-10 rounded object-cover flex-shrink-0"
							/>
						) : (
							<div className="w-10 h-10 rounded bg-muted flex items-center justify-center flex-shrink-0">
								<Music2 className="w-5 h-5 text-muted-foreground" />
							</div>
						)}
						<div className="flex-1 min-w-0">
							<p className="text-sm font-medium truncate">
								{current.title}
							</p>
							<p className="text-xs text-muted-foreground truncate">
								{player.error ? (
									<span className="text-destructive">
										{player.error}
									</span>
								) : (
									current.artist
								)}
							</p>
						</div>
						<div className="flex items-center gap-1">
							<button
								onClick={() =>
									options.setShuffle(!options.shuffle)
								}
								className={`hidden md:inline-flex ${BUTTON_CLASS} ${options.shuffle ? "text-primary" : ""}`}
								aria-label="Shuffle"
								aria-pressed={options.shuffle}
								title={
									options.shuffle
										? "Shuffle is on"
										: "Shuffle"
								}
							>
								<Shuffle className="w-4 h-4" />
							</button>
							<button
								onClick={player.previous}
								className={BUTTON_CLASS}
								aria-label="Previous track"
								title="Previous track"
							>
								<SkipBack className="w-5 h-5" />
							</button>
							<button
								onClick={player.toggle}
								className="p-2 rounded-full bg-primary text-primary-foreground hover:opacity-90 transition cursor-pointer"
								aria-label={player.playing ? "Pause" : "Play"}
								title={player.playing ? "Pause" : "Play"}
							>
								{player.loading ? (
									<Loader2 className="w-5 h-5 animate-spin" />
								) : (
									<PlayPauseIcon
										playing={player.playing}
										className="w-5 h-5"
									/>
								)}
							</button>
							<button
								onClick={player.next}
								disabled={!hasNext}
								className={BUTTON_CLASS}
								aria-label="Next track"
								title="Next track"
							>
								<SkipForward className="w-5 h-5" />
							</button>
							<button
								onClick={() =>
									options.setRepeat(
										nextRepeat(options.repeat),
									)
								}
								className={`hidden md:inline-flex ${BUTTON_CLASS} ${options.repeat !== "off" ? "text-primary" : ""}`}
								aria-label={`Repeat, ${options.repeat}`}
								title={REPEAT_TITLES[options.repeat]}
							>
								<RepeatIcon
									repeat={options.repeat}
									className="w-4 h-4"
								/>
							</button>
						</div>
						<div className="hidden md:flex items-center gap-1">
							<button
								onClick={() =>
									volumeStore.set({
										volume: volume === 0 ? 1 : volume,
										muted: !muted,
									})
								}
								className={BUTTON_CLASS}
								aria-label={muted ? "Unmute" : "Mute"}
								title={muted ? "Unmute" : "Mute"}
							>
								<VolumeIcon className="w-4 h-4" />
							</button>
							<input
								type="range"
								min="0"
								max="1"
								step="0.01"
								value={muted ? 0 : volume}
								onChange={(event) => {
									const next = parseFloat(event.target.value);
									volumeStore.set({
										volume: next,
										muted: next === 0,
									});
								}}
								aria-label="Volume"
								className="w-20 h-1.5 bg-muted rounded-full appearance-none cursor-pointer [&::-webkit-slider-thumb]:appearance-none [&::-webkit-slider-thumb]:w-3 [&::-webkit-slider-thumb]:h-3 [&::-webkit-slider-thumb]:bg-primary [&::-webkit-slider-thumb]:rounded-full [&::-webkit-slider-thumb]:cursor-pointer [&::-moz-range-thumb]:w-3 [&::-moz-range-thumb]:h-3 [&::-moz-range-thumb]:bg-primary [&::-moz-range-thumb]:rounded-full [&::-moz-range-thumb]:border-0 [&::-moz-range-thumb]:cursor-pointer"
							/>
						</div>
						<span
							className="hidden md:flex items-center gap-1 text-xs text-muted-foreground whitespace-nowrap"
							title="Position in queue"
						>
							<ListMusic className="w-4 h-4" />
							{player.index + 1} / {player.queue.length}
						</span>
						{options.sleepTimer && (
							<span
								className="hidden md:flex items-center gap-1 text-xs text-primary whitespace-nowrap"
								title="Sleep timer"
							>
								<Moon className="w-4 h-4" />
								{options.sleepTimer.kind === "item"
									? "End of track"
									: options.sleepSecondsLeft !== null
										? `${Math.ceil(options.sleepSecondsLeft / 60)} min`
										: null}
							</span>
						)}
						<button
							onClick={() => setOptionsOpen((value) => !value)}
							className={`hidden md:inline-flex ${BUTTON_CLASS} ${musicOptionsActive(options) ? "text-primary" : ""}`}
							aria-label="Music options"
							aria-haspopup="dialog"
							aria-expanded={optionsOpen}
							title={
								options.rate !== 1
									? `Shuffle, repeat, crossfade, speed and sleep timer. Playing at ${options.rate}x`
									: "Shuffle, repeat, crossfade, speed and sleep timer"
							}
						>
							<SlidersHorizontal className="w-4 h-4" />
						</button>
						<button
							onClick={() => setExpanded((value) => !value)}
							className={BUTTON_CLASS}
							aria-label={
								expanded
									? "Close the now playing view"
									: "Show lyrics and details"
							}
							aria-expanded={expanded}
							title={expanded ? "Close" : "Lyrics and details"}
						>
							<ChevronUp
								className="w-4 h-4 transition"
								style={{
									transform: expanded
										? "rotate(180deg)"
										: undefined,
								}}
							/>
						</button>
						<PlayOnButton
							className={BUTTON_CLASS}
							iconClassName="w-4 h-4"
							menuStyle={{ bottom: 96, right: 16 }}
							item={{
								mediaType: "track",
								mediaId: current.id,
								getPosition: () => position,
								audioIndex: null,
								subtitleIndex: null,
							}}
							onHandoff={player.pause}
						/>
						<button
							onClick={player.close}
							className={BUTTON_CLASS}
							aria-label="Close player"
							title="Close player"
						>
							<X className="w-4 h-4" />
						</button>
					</div>
				</div>
			</div>
			{optionsOpen && (
				<MusicOptionsMenu
					options={options}
					onClose={() => setOptionsOpen(false)}
					bottomOffset="calc(5rem + var(--tabbar) + var(--below-bars) + 8px)"
				/>
			)}
			{expanded && (
				<NowPlayingView
					onClose={() => setExpanded(false)}
					bottomOffset="calc(5rem + var(--tabbar) + var(--below-bars))"
					className={`now-playing-below-nav transition-all duration-300 ${collapsed ? "md:ml-20" : "md:ml-64"}`}
				/>
			)}
		</>
	);
}
