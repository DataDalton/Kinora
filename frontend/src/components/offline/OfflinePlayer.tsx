"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
	AlertCircle,
	ArrowLeft,
	Loader2,
	Maximize,
	Minimize,
	Music,
	Play,
	RotateCcw,
	RotateCw,
	Volume2,
	VolumeX,
} from "lucide-react";
import PlayPauseIcon from "@/components/player/PlayPauseIcon";
import SeekBar from "@/components/player/SeekBar";
import SelectDropdown from "@/components/SelectDropdown";
import { formatTimecode } from "@/lib/playback/time";
import { updateDownload, type LocalDownload } from "@/lib/offline/db";
import { EXPIRED_MESSAGE, playRefusal } from "@/lib/offline/licence";
import { recordOfflineProgress } from "@/lib/offline/manager";
import {
	countOfflineSeconds,
	offlineLimitReason,
	type OfflineViewer,
} from "@/lib/offline/viewer";
import { storedMedia, storedSubtitle } from "@/lib/offline/storage";

const SKIP_SECONDS = 10;
// How often the position is kept while playing.
const PROGRESS_INTERVAL_MS = 10_000;
const CONTROL_BUTTON_CLASS =
	"p-2 rounded-full text-white hover:bg-white/20 transition cursor-pointer disabled:opacity-50";
const SUBTITLES_OFF = -1;
const SUBTITLE_FIELD_CLASS =
	"w-48 flex items-center justify-between gap-2 px-3 py-2 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm text-left cursor-pointer disabled:opacity-50";

interface LoadedSubtitle {
	index: number;
	label: string;
	url: string;
	isDefault: boolean;
}

function subtitleLabel(subtitle: LocalDownload["subtitles"][number]): string {
	const parts = [subtitle.title, subtitle.language?.toUpperCase()].filter(
		Boolean,
	);
	const label = parts.join(" ") || `Track ${subtitle.index}`;
	return subtitle.forced ? `${label} (forced)` : label;
}

function bufferedEnd(media: HTMLMediaElement): number {
	const { buffered, currentTime } = media;
	for (let index = 0; index < buffered.length; index++) {
		if (
			buffered.start(index) <= currentTime + 0.5 &&
			buffered.end(index) >= currentTime
		)
			return buffered.end(index);
	}
	return currentTime;
}

// Plays a download from this device's storage with no network. Watch progress is kept on
// the device and sent once the server can be reached. A download whose licence was
// refused or ran out does not play, and playback stops at the bedtime and the daily watch time
// of the profile watching.
export default function OfflinePlayer({
	download,
	viewer = null,
	onExit,
}: {
	download: LocalDownload;
	viewer?: OfflineViewer | null;
	onExit: () => void;
}) {
	const mediaRef = useRef<HTMLVideoElement | null>(null);
	const stageRef = useRef<HTMLDivElement>(null);
	const [source, setSource] = useState<string | null>(null);
	const [subtitles, setSubtitles] = useState<LoadedSubtitle[]>([]);
	const [subtitleChoice, setSubtitleChoice] = useState(SUBTITLES_OFF);
	const [loadError, setLoadError] = useState<string | null>(null);
	const [playing, setPlaying] = useState(false);
	const [currentTime, setCurrentTime] = useState(0);
	const [duration, setDuration] = useState(download.duration ?? 0);
	const [buffered, setBuffered] = useState(0);
	const [muted, setMuted] = useState(false);
	const [fullscreen, setFullscreen] = useState(false);
	const [limit, setLimit] = useState(() => offlineLimitReason(viewer));
	const refusal = playRefusal(download);
	const isAudio =
		download.mediaType === "track" ||
		(download.contentType ?? "").startsWith("audio/");

	useEffect(() => {
		if (refusal || limit) return;
		let cancelled = false;
		const urls: string[] = [];
		(async () => {
			const blob = await storedMedia(
				download.id,
				download.chunkCount,
				download.contentType,
			);
			if (cancelled) return;
			if (!blob) {
				setLoadError(
					"The saved file is missing from this device. Download it again.",
				);
				return;
			}
			const url = URL.createObjectURL(blob);
			urls.push(url);
			const loaded: LoadedSubtitle[] = [];
			for (const subtitle of download.subtitles) {
				if (!subtitle.stored) continue;
				const file = await storedSubtitle(download.id, subtitle.index);
				if (!file) continue;
				const subtitleUrl = URL.createObjectURL(
					new Blob([file], { type: "text/vtt" }),
				);
				urls.push(subtitleUrl);
				loaded.push({
					index: subtitle.index,
					label: subtitleLabel(subtitle),
					url: subtitleUrl,
					isDefault: subtitle.default || subtitle.forced,
				});
			}
			if (cancelled) return;
			setSubtitles(loaded);
			setSubtitleChoice(
				loaded.find((subtitle) => subtitle.isDefault)?.index ??
					SUBTITLES_OFF,
			);
			setSource(url);
		})().catch(() => {
			if (!cancelled)
				setLoadError(
					"The saved file could not be read on this device.",
				);
		});
		return () => {
			cancelled = true;
			urls.forEach((url) => URL.revokeObjectURL(url));
		};
		// The download's files do not change while it plays.
		// eslint-disable-next-line react-hooks/exhaustive-deps
	}, [download.id]);

	const keepPosition = useCallback(
		(ended = false) => {
			const media = mediaRef.current;
			if (!media || !Number.isFinite(media.currentTime)) return;
			const position = media.currentTime;
			const length = Number.isFinite(media.duration)
				? media.duration
				: download.duration;
			void recordOfflineProgress(download, position, length, ended);
			void updateDownload(download.id, (current) => ({
				...current,
				position: ended ? 0 : position,
			}));
		},
		[download],
	);

	useEffect(() => {
		const media = mediaRef.current;
		if (!media || !source) return;
		const timer = window.setInterval(() => {
			if (media.paused) return;
			keepPosition();
			if (!viewer) return;
			countOfflineSeconds(viewer.id, PROGRESS_INTERVAL_MS / 1000);
			const reason = offlineLimitReason(viewer);
			if (reason) {
				media.pause();
				setLimit(reason);
			}
		}, PROGRESS_INTERVAL_MS);
		const onHidden = () => {
			if (document.visibilityState === "hidden") keepPosition();
		};
		const onPageHide = () => keepPosition();
		document.addEventListener("visibilitychange", onHidden);
		window.addEventListener("pagehide", onPageHide);
		return () => {
			window.clearInterval(timer);
			document.removeEventListener("visibilitychange", onHidden);
			window.removeEventListener("pagehide", onPageHide);
			keepPosition();
		};
	}, [source, keepPosition, viewer]);

	useEffect(() => {
		const media = mediaRef.current;
		if (!media) return;
		for (let index = 0; index < media.textTracks.length; index++) {
			const track = media.textTracks[index];
			track.mode =
				track.id === `offline-sub-${subtitleChoice}`
					? "showing"
					: "disabled";
		}
	}, [subtitleChoice, subtitles, source]);

	useEffect(() => {
		const onChange = () => setFullscreen(!!document.fullscreenElement);
		document.addEventListener("fullscreenchange", onChange);
		return () => document.removeEventListener("fullscreenchange", onChange);
	}, []);

	const togglePlay = () => {
		const media = mediaRef.current;
		if (!media) return;
		if (media.paused) void media.play().catch(() => {});
		else media.pause();
	};

	const seekTo = (seconds: number) => {
		const media = mediaRef.current;
		if (!media) return;
		media.currentTime = Math.max(
			0,
			Math.min(
				seconds,
				Number.isFinite(media.duration) ? media.duration : seconds,
			),
		);
	};

	const toggleFullscreen = () => {
		if (document.fullscreenElement) void document.exitFullscreen();
		else void stageRef.current?.requestFullscreen?.().catch(() => {});
	};

	useEffect(() => {
		const onKey = (event: KeyboardEvent) => {
			if (event.key === "Escape" && !document.fullscreenElement) onExit();
			else if (event.key === " " || event.key === "k") {
				event.preventDefault();
				togglePlay();
			} else if (event.key === "ArrowLeft")
				seekTo((mediaRef.current?.currentTime ?? 0) - SKIP_SECONDS);
			else if (event.key === "ArrowRight")
				seekTo((mediaRef.current?.currentTime ?? 0) + SKIP_SECONDS);
		};
		window.addEventListener("keydown", onKey);
		return () => window.removeEventListener("keydown", onKey);
	});

	const message = limit
		? limit
		: loadError
			? loadError
			: refusal?.kind === "refused"
				? refusal.message
				: refusal?.kind === "expired"
					? EXPIRED_MESSAGE
					: refusal?.kind === "notStored"
						? "This download is not saved on this device yet."
						: null;

	return (
		<div
			ref={stageRef}
			className="fixed inset-0 z-[60] overflow-hidden flex flex-col"
			style={{ backgroundColor: "#000" }}
			data-testid="offline-player"
		>
			<div className="flex items-center gap-3 p-4 text-white">
				<button
					onClick={onExit}
					className={CONTROL_BUTTON_CLASS}
					aria-label="Back to downloads"
				>
					<ArrowLeft className="w-6 h-6" />
				</button>
				<div className="min-w-0">
					<p className="font-semibold truncate">{download.title}</p>
					{download.subtitle && (
						<p className="text-sm text-white/80 truncate">
							{download.subtitle}
						</p>
					)}
				</div>
			</div>
			<div
				className="flex-1 flex items-center justify-center"
				style={{ minHeight: 0 }}
			>
				{message ? (
					<div className="max-w-md w-full bg-card text-card-foreground border border-border rounded-xl shadow-2xl p-6 text-center space-y-4">
						<AlertCircle className="w-10 h-10 text-destructive mx-auto" />
						<p className="text-sm">{message}</p>
					</div>
				) : !source ? (
					<Loader2 className="w-12 h-12 text-white animate-spin" />
				) : (
					<>
						{isAudio && (
							<div className="flex flex-col items-center gap-4 text-white">
								{download.posterUrl ? (
									// A poster from TMDB, which loads only while online.
									// eslint-disable-next-line @next/next/no-img-element
									<img
										src={download.posterUrl}
										alt=""
										className="w-48 h-48 object-cover rounded-lg"
									/>
								) : (
									<Music className="w-16 h-16" />
								)}
							</div>
						)}
						<video
							ref={mediaRef}
							src={source}
							className={isAudio ? "hidden" : "w-full h-full"}
							style={{ objectFit: "contain" }}
							playsInline
							autoPlay
							onClick={togglePlay}
							onLoadedMetadata={(event) => {
								const media = event.currentTarget;
								setDuration(media.duration);
								const resume = download.position ?? 0;
								if (resume > 0 && resume < media.duration - 5)
									media.currentTime = resume;
							}}
							onTimeUpdate={(event) => {
								setCurrentTime(event.currentTarget.currentTime);
								setBuffered(bufferedEnd(event.currentTarget));
							}}
							onPlay={() => setPlaying(true)}
							onPause={() => {
								setPlaying(false);
								if (!mediaRef.current?.ended) keepPosition();
							}}
							onSeeked={() => keepPosition()}
							onEnded={() => keepPosition(true)}
							onVolumeChange={(event) =>
								setMuted(event.currentTarget.muted)
							}
							data-testid="offline-media"
						>
							{subtitles.map((subtitle) => (
								<track
									key={subtitle.index}
									id={`offline-sub-${subtitle.index}`}
									kind="subtitles"
									src={subtitle.url}
									label={subtitle.label}
								/>
							))}
						</video>
					</>
				)}
			</div>
			{source && !message && (
				<div className="p-4 space-y-2 text-white">
					<SeekBar
						currentTime={currentTime}
						duration={duration}
						bufferedEnd={buffered}
						onSeek={seekTo}
					/>
					<div className="flex items-center gap-2">
						<button
							onClick={togglePlay}
							className={CONTROL_BUTTON_CLASS}
							aria-label={playing ? "Pause" : "Play"}
						>
							<PlayPauseIcon playing={playing} />
						</button>
						<button
							onClick={() => seekTo(currentTime - SKIP_SECONDS)}
							className={CONTROL_BUTTON_CLASS}
							aria-label={`Back ${SKIP_SECONDS} seconds`}
						>
							<RotateCcw className="w-5 h-5" />
						</button>
						<button
							onClick={() => seekTo(currentTime + SKIP_SECONDS)}
							className={CONTROL_BUTTON_CLASS}
							aria-label={`Forward ${SKIP_SECONDS} seconds`}
						>
							<RotateCw className="w-5 h-5" />
						</button>
						<button
							onClick={() => {
								if (mediaRef.current)
									mediaRef.current.muted =
										!mediaRef.current.muted;
							}}
							className={CONTROL_BUTTON_CLASS}
							aria-label={muted ? "Unmute" : "Mute"}
						>
							{muted ? (
								<VolumeX className="w-5 h-5" />
							) : (
								<Volume2 className="w-5 h-5" />
							)}
						</button>
						<span className="text-sm font-mono whitespace-nowrap">
							{formatTimecode(currentTime)} /{" "}
							{formatTimecode(duration)}
						</span>
						<div className="flex-1" />
						{subtitles.length > 0 && (
							<SelectDropdown
								value={subtitleChoice}
								options={[
									{
										value: SUBTITLES_OFF,
										label: "Subtitles off",
									},
									...subtitles.map((subtitle) => ({
										value: subtitle.index,
										label: subtitle.label,
									})),
								]}
								onChange={setSubtitleChoice}
								ariaLabel="Subtitles"
								className={SUBTITLE_FIELD_CLASS}
							/>
						)}
						{!isAudio && (
							<button
								onClick={toggleFullscreen}
								className={CONTROL_BUTTON_CLASS}
								aria-label={
									fullscreen
										? "Exit full screen"
										: "Full screen"
								}
							>
								{fullscreen ? (
									<Minimize className="w-5 h-5" />
								) : (
									<Maximize className="w-5 h-5" />
								)}
							</button>
						)}
					</div>
				</div>
			)}
		</div>
	);
}
