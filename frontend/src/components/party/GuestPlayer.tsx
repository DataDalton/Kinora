"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
	AlertCircle,
	Captions,
	LogOut,
	Maximize,
	Minimize,
	Minus,
	MonitorPlay,
	Music2,
	Play,
	Plus,
	Users,
	Volume2,
	VolumeX,
} from "lucide-react";
import PlayPauseIcon from "@/components/player/PlayPauseIcon";
import SelectDropdown from "@/components/SelectDropdown";
import SeekBar from "@/components/player/SeekBar";
import { FADE_CLASS, fadeStyle } from "@/components/player/usePresence";
import { useSubtitles } from "@/components/player/useSubtitles";
import { streamTokenFromUrl, type PlaybackSession } from "@/lib/api/playback";
import { apiErrorMessage } from "@/lib/apiError";
import { attachStream } from "@/lib/playback/attachStream";
import { detectCapabilities } from "@/lib/playback/capabilities";
import {
	audioTrackLabel,
	qualityLabel,
	subtitleTrackLabel,
} from "@/lib/playback/labels";
import { clampOffset, formatOffset } from "@/lib/playback/subtitles/offset";
import { CUE_TARGET_ATTRIBUTE } from "@/lib/playback/subtitles/style";
import { isClientRendered, vttUrlOf } from "@/lib/playback/subtitles/tracks";
import { formatTimecode } from "@/lib/playback/time";
import { RealtimeClient } from "@/lib/realtime";
import {
	createGuestSession,
	guestSocketBase,
	reportGuestProgress,
	stopGuestSession,
	type GuestPartyView,
	type PartySnapshot,
} from "@/lib/party/api";
import {
	heightOfPartyQuality,
	heightsWithin,
	originalWithin,
} from "@/lib/party/quality";
import { PartyRoom } from "@/lib/party/room";
import PartyClosingBanner from "./PartyClosingBanner";
import PartyPanel, { usePartyView } from "./PartyPanel";
import { usePartyQuality } from "./usePartyQuality";
import ReactionOverlay, { type ReactionOverlayHandle } from "./ReactionOverlay";

const PROGRESS_INTERVAL_MS = 10_000;
const CONTROLS_HIDE_MS = 3000;
const NO_SUBTITLES = -1;
// The quality dropdown's value for the file's own picture.
const ORIGINAL_QUALITY = 0;
// Change of the subtitle delay buttons, in milliseconds.
const OFFSET_BUTTON_STEP_MS = 100;
const CONTROL_BUTTON_CLASS =
	"p-2 rounded-full text-white hover:bg-white/20 transition cursor-pointer disabled:opacity-50";
const FIELD_CLASS =
	"w-full flex items-center justify-between gap-2 px-3 py-2 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm text-left cursor-pointer disabled:opacity-50";

// The player of a watch party guest. It plays only the party's item, through the guest
// routes, and has only the controls a guest may use. Play, pause and seeking show only when
// the host lets guests steer. Subtitles draw like in the member player, text as WebVTT, ASS
// with the file's fonts and PGS on a canvas, with a delay the guest sets for this visit.
// When the host moves the party to another item, the guest's stream follows. The guest starts
// at the party's quality and may pick lower, never higher.
export default function GuestPlayer({
	snapshot,
	guestToken,
	onLeave,
}: {
	snapshot: PartySnapshot;
	guestToken: string;
	onLeave: () => void;
}) {
	const videoRef = useRef<HTMLVideoElement>(null);
	const overlayRef = useRef<ReactionOverlayHandle>(null);
	// Holds the canvas that ASS and PGS subtitles draw on.
	const subtitleOverlayRef = useRef<HTMLDivElement>(null);
	// Rendered only in the browser, after the guest's snapshot arrived.
	const [client] = useState(
		() => new RealtimeClient(guestSocketBase(), () => guestToken),
	);
	const [room] = useState(() => new PartyRoom(snapshot, client));
	const [session, setSession] = useState<PlaybackSession | null>(null);
	const [error, setError] = useState<string | null>(null);
	const [playing, setPlaying] = useState(false);
	const [currentTime, setCurrentTime] = useState(0);
	const [duration, setDuration] = useState(0);
	const [muted, setMuted] = useState(false);
	const [subtitleIndex, setSubtitleIndex] = useState<number>(NO_SUBTITLES);
	const [panelOpen, setPanelOpen] = useState(false);
	// Width the open party panel covers at the right, kept clear by the top and bottom bars.
	const [panelInset, setPanelInset] = useState(0);
	const [controlsVisible, setControlsVisible] = useState(true);
	const [fullscreen, setFullscreen] = useState(false);
	const hideTimer = useRef<number | null>(null);
	const sessionSeq = useRef(0);
	// The tallest picture the guest's streams ask for, null for the file's own.
	const [maxHeight, setMaxHeight] = useState<number | null>(() =>
		heightOfPartyQuality((snapshot.party as GuestPartyView).quality),
	);
	const maxHeightRef = useRef(maxHeight);

	useEffect(() => {
		client.connect();
		room.start();
		const stopReactions = room.onReaction((reaction) =>
			overlayRef.current?.show(reaction.kind, reaction.by),
		);
		return () => {
			stopReactions();
			room.stop();
			client.close();
		};
	}, [client, room]);

	const view = usePartyView(room);
	const ended = view.ended;
	const canControl = view.me.canControl && !ended;

	useEffect(() => {
		if (ended) client.close();
	}, [ended, client]);

	const openSession = useCallback(
		async (
			changes: { audioStreamIndex?: number; startPosition?: number } = {},
		) => {
			const seq = ++sessionSeq.current;
			try {
				const capabilities = await detectCapabilities();
				const created = await createGuestSession(guestToken, {
					startPosition:
						videoRef.current && videoRef.current.currentTime > 0
							? videoRef.current.currentTime
							: room.currentPosition(),
					...(maxHeightRef.current !== null
						? { maxHeight: maxHeightRef.current }
						: {}),
					...changes,
					capabilities,
				});
				if (seq === sessionSeq.current) {
					setSession(created);
					return;
				}
				// A newer request or leaving the player replaced this session before it played.
				const token = streamTokenFromUrl(created.streamUrl);
				if (token)
					stopGuestSession(
						created.playSessionId,
						token,
						created.startPosition,
					);
			} catch (cause) {
				if (seq === sessionSeq.current)
					setError(
						apiErrorMessage(cause, "The stream could not start."),
					);
			}
		},
		[guestToken, room],
	);

	// Leaving the player discards a session request still in flight, which then stops its session.
	useEffect(() => {
		const seq = sessionSeq;
		void openSession();
		return () => {
			seq.current++;
		};
	}, [openSession]);

	// The host moved the party to another item. The guest's stream starts on it where the
	// party is, with subtitles off since the new item has its own tracks.
	useEffect(
		() =>
			room.onMessage((message) => {
				if (message.type !== "party_moved") return;
				setSubtitleIndex(NO_SUBTITLES);
				setError(null);
				void openSession({ startPosition: room.currentPosition() });
			}),
		[room, openSession],
	);

	const sourceHeight = session?.video?.height ?? null;
	const chooseHeight = (height: number | null) => {
		maxHeightRef.current = height;
		setMaxHeight(height);
		void openSession();
	};
	const partyQuality = usePartyQuality(room, {
		chosenHeight: maxHeight,
		sourceHeight,
		applyHeight: chooseHeight,
	});
	const qualityOptions = [
		...(originalWithin(sourceHeight, partyQuality.capHeight)
			? [{ value: ORIGINAL_QUALITY, label: "Original" }]
			: []),
		...heightsWithin(sourceHeight, partyQuality.capHeight).map(
			(height) => ({ value: height, label: qualityLabel(height) }),
		),
	];
	const qualityChoice =
		maxHeight === null ||
		(sourceHeight !== null && maxHeight >= sourceHeight)
			? ORIGINAL_QUALITY
			: maxHeight;

	const subtitles = useSubtitles({
		videoRef,
		overlayRef: subtitleOverlayRef,
		session,
		mediaType: view.party.mediaType,
		mediaId: 0,
		activeIndex: subtitleIndex === NO_SUBTITLES ? null : subtitleIndex,
		onTrackReady: () => {},
		persistOffsets: false,
	});

	// Points the video at the session and keeps the session alive until it ends.
	useEffect(() => {
		const video = videoRef.current;
		if (!session || !video) return;
		let cancelled = false;
		let detach: (() => void) | null = null;
		const token = streamTokenFromUrl(session.streamUrl);
		const detachRoom = room.attach(video);
		attachStream(video, session, {
			startPosition: session.startPosition,
			onFatalError: (message) => {
				if (!cancelled) setError(message);
			},
		}).then(
			(stop) => {
				if (cancelled) stop();
				else detach = stop;
			},
			() =>
				!cancelled && setError("The player could not load the stream."),
		);
		const report = () => {
			if (!token) return;
			reportGuestProgress(session.playSessionId, token, {
				position: video.currentTime,
				paused: video.paused,
			}).then(
				(reason) => {
					if (reason && !cancelled) {
						video.pause();
						setError(reason);
					}
				},
				() => {},
			);
		};
		const timer = window.setInterval(report, PROGRESS_INTERVAL_MS);
		const onPageHide = () => {
			if (token)
				stopGuestSession(
					session.playSessionId,
					token,
					video.currentTime,
				);
		};
		window.addEventListener("pagehide", onPageHide);
		return () => {
			cancelled = true;
			window.clearInterval(timer);
			window.removeEventListener("pagehide", onPageHide);
			if (token)
				stopGuestSession(
					session.playSessionId,
					token,
					video.currentTime,
				);
			detachRoom();
			detach?.();
		};
	}, [session, room]);

	useEffect(() => {
		const video = videoRef.current;
		if (!video) return;
		const onPlay = () => setPlaying(true);
		const onPause = () => setPlaying(false);
		const onTime = () => setCurrentTime(video.currentTime);
		const onDuration = () => {
			if (Number.isFinite(video.duration)) setDuration(video.duration);
		};
		video.addEventListener("play", onPlay);
		video.addEventListener("pause", onPause);
		video.addEventListener("timeupdate", onTime);
		video.addEventListener("durationchange", onDuration);
		return () => {
			video.removeEventListener("play", onPlay);
			video.removeEventListener("pause", onPause);
			video.removeEventListener("timeupdate", onTime);
			video.removeEventListener("durationchange", onDuration);
		};
	}, []);

	// Shows the chosen WebVTT subtitle and hides the others. ASS and PGS tracks draw on the
	// subtitle canvas instead, so their WebVTT versions stay hidden.
	const showingVttIndex =
		subtitles.renderMode === "vtt" ? subtitleIndex : NO_SUBTITLES;
	useEffect(() => {
		const video = videoRef.current;
		if (!video?.textTracks) return;
		const apply = () => {
			for (let index = 0; index < video.textTracks.length; index++) {
				const track = video.textTracks[index];
				track.mode =
					track.id === `sub-${showingVttIndex}`
						? "showing"
						: "disabled";
			}
		};
		apply();
		video.textTracks.addEventListener?.("addtrack", apply);
		return () => video.textTracks.removeEventListener?.("addtrack", apply);
	}, [showingVttIndex, session]);

	useEffect(() => {
		const onChange = () =>
			setFullscreen(document.fullscreenElement !== null);
		document.addEventListener("fullscreenchange", onChange);
		return () => document.removeEventListener("fullscreenchange", onChange);
	}, []);

	const showControls = () => {
		setControlsVisible(true);
		if (hideTimer.current !== null) window.clearTimeout(hideTimer.current);
		hideTimer.current = window.setTimeout(
			() => setControlsVisible(false),
			CONTROLS_HIDE_MS,
		);
	};

	useEffect(
		() => () => {
			if (hideTimer.current !== null)
				window.clearTimeout(hideTimer.current);
		},
		[],
	);

	const togglePlay = () => {
		const video = videoRef.current;
		if (!video || !canControl) return;
		if (video.paused) void video.play().catch(() => {});
		else video.pause();
	};

	const toggleFullscreen = () => {
		if (document.fullscreenElement) {
			void document.exitFullscreen().catch(() => {});
		} else {
			void document.documentElement.requestFullscreen?.().catch(() => {});
		}
	};

	// Every track the browser draws, text, ASS and PGS. Burned in tracks need the server.
	const textTracks = subtitles.tracks.filter(isClientRendered);
	const nudgeOffset = (deltaMs: number) => {
		if (subtitleIndex === NO_SUBTITLES) return;
		subtitles.setOffset(
			subtitleIndex,
			clampOffset(subtitles.offsetMs + deltaMs),
		);
	};
	const shown = controlsVisible || !playing || panelOpen;

	return (
		<div
			className="relative w-full h-full overflow-hidden"
			style={{
				backgroundColor: "#000",
				cursor: shown ? undefined : "none",
			}}
			onMouseMove={showControls}
			onPointerDown={showControls}
		>
			<video
				ref={videoRef}
				className="absolute inset-0 w-full h-full object-contain"
				poster={session?.media.backdropUrl ?? undefined}
				playsInline
				preload="auto"
				muted={muted}
				aria-label={view.party.title}
				onClick={togglePlay}
				{...{ [CUE_TARGET_ATTRIBUTE]: "" }}
			>
				{/* The map's value is not named track, since the compiler renames a variable of the
				    same name as the element and the build then writes an unknown tag. */}
				{subtitles.tracks
					.filter((entry) => vttUrlOf(entry))
					.map((entry) => (
						<track
							key={`${session?.playSessionId}-${entry.index}`}
							id={`sub-${entry.index}`}
							kind="subtitles"
							src={vttUrlOf(entry) ?? undefined}
							srcLang={entry.language ?? undefined}
							label={entry.title ?? entry.language ?? undefined}
						/>
					))}
			</video>
			<div
				ref={subtitleOverlayRef}
				className="absolute inset-0 pointer-events-none"
				data-testid="subtitle-overlay"
			/>

			<ReactionOverlay ref={overlayRef} bottom={shown ? 128 : 32} />

			{!panelOpen && !ended && view.closing && (
				<div
					className="absolute left-0 right-0 flex justify-center px-4"
					style={{ top: 96 }}
				>
					<PartyClosingBanner room={room} tone="overlay" />
				</div>
			)}

			{(error || ended) && (
				<div className="absolute inset-0 flex items-center justify-center p-6 bg-black/80">
					<div className="max-w-md w-full bg-card text-card-foreground border border-border rounded-xl shadow-2xl p-6 text-center space-y-4">
						<AlertCircle className="w-10 h-10 text-destructive mx-auto" />
						<p className="text-sm">{ended ?? error}</p>
						<button
							onClick={onLeave}
							className="inline-flex items-center gap-2 px-4 py-2 bg-muted rounded-lg hover:bg-muted/80 transition font-medium cursor-pointer"
						>
							Close
						</button>
					</div>
				</div>
			)}

			<div
				className={`${FADE_CLASS} absolute top-0 left-0 right-0 px-4 pt-4 flex items-start gap-3`}
				style={{
					...fadeStyle(shown, 0, -12),
					right: panelInset,
					paddingBottom: 48,
					backgroundImage:
						"linear-gradient(to bottom, rgba(0, 0, 0, 0.8), transparent)",
				}}
			>
				<div className="flex-1 min-w-0" style={{ paddingTop: 4 }}>
					<h1 className="text-xl font-semibold text-white truncate">
						{view.party.title}
					</h1>
					<p className="text-sm text-white/80 truncate">
						Watch party with {snapshot.party.hostName}
						{!canControl &&
							!ended &&
							" · the host has the controls"}
					</p>
				</div>
				<button
					onClick={() => setPanelOpen(true)}
					aria-label="Chat and people"
					title="Chat and people"
					className="flex items-center gap-2 px-3 py-2 rounded-lg bg-white/10 text-white hover:bg-white/20 transition text-sm font-medium cursor-pointer"
				>
					<Users className="w-4 h-4" />
					{/* Phones show the icons alone so the title keeps its room. */}
					<span className="hidden sm:inline">Chat and people</span>
				</button>
				<button
					onClick={onLeave}
					aria-label="Leave"
					title="Leave"
					className="flex items-center gap-2 px-3 py-2 rounded-lg bg-white/10 text-white hover:bg-white/20 transition text-sm font-medium cursor-pointer"
				>
					<LogOut className="w-4 h-4" />
					<span className="hidden sm:inline">Leave</span>
				</button>
			</div>

			<div
				className={`${FADE_CLASS} absolute bottom-0 left-0 right-0 bg-gradient-to-t from-black/90 via-black/40 to-transparent px-4 pb-4`}
				style={{
					...fadeStyle(shown, 0, 12),
					right: panelInset,
					paddingTop: 64,
				}}
			>
				{canControl ? (
					<SeekBar
						currentTime={currentTime}
						duration={duration || session?.duration || 0}
						bufferedEnd={currentTime}
						onSeek={(seconds) => {
							const video = videoRef.current;
							if (video) video.currentTime = seconds;
						}}
					/>
				) : (
					<div className="h-1.5 bg-white/10 rounded-full overflow-hidden">
						<div
							className="h-full bg-primary"
							style={{
								width: `${Math.min(100, (currentTime / Math.max(1, duration || session?.duration || 1)) * 100)}%`,
							}}
						/>
					</div>
				)}
				<div className="flex flex-wrap items-center gap-1 mt-1">
					{canControl && (
						<button
							onClick={togglePlay}
							className={CONTROL_BUTTON_CLASS}
							aria-label={playing ? "Pause" : "Play"}
						>
							<PlayPauseIcon playing={playing} />
						</button>
					)}
					<button
						onClick={() => setMuted(!muted)}
						className={CONTROL_BUTTON_CLASS}
						aria-label={muted ? "Unmute" : "Mute"}
					>
						{muted ? (
							<VolumeX className="w-5 h-5" />
						) : (
							<Volume2 className="w-5 h-5" />
						)}
					</button>
					<span className="ml-2 text-sm text-white font-mono whitespace-nowrap">
						{formatTimecode(currentTime)}
						<span className="text-white/80">
							{" / "}
							{formatTimecode(duration || session?.duration || 0)}
						</span>
					</span>
					<div className="flex items-center gap-2 ml-auto">
						{subtitles.rendererError && (
							<span className="text-sm text-white/80">
								{subtitles.rendererError}
							</span>
						)}
						{subtitleIndex !== NO_SUBTITLES && (
							<div className="flex items-center gap-1">
								<button
									onClick={() =>
										nudgeOffset(-OFFSET_BUTTON_STEP_MS)
									}
									className={CONTROL_BUTTON_CLASS}
									aria-label="Show subtitles earlier"
									title="Show subtitles earlier"
								>
									<Minus className="w-4 h-4" />
								</button>
								<span
									className="text-sm text-white font-mono whitespace-nowrap"
									aria-label="Subtitle delay"
								>
									{formatOffset(subtitles.offsetMs)}
								</span>
								<button
									onClick={() =>
										nudgeOffset(OFFSET_BUTTON_STEP_MS)
									}
									className={CONTROL_BUTTON_CLASS}
									aria-label="Show subtitles later"
									title="Show subtitles later"
								>
									<Plus className="w-4 h-4" />
								</button>
							</div>
						)}
						{textTracks.length > 0 && (
							<div className="w-48 flex items-center gap-1">
								<Captions className="w-5 h-5 text-white shrink-0" />
								<SelectDropdown
									value={subtitleIndex}
									options={[
										{
											value: NO_SUBTITLES,
											label: "Subtitles off",
										},
										...textTracks.map(
											(track, position) => ({
												value: track.index,
												label: subtitleTrackLabel(
													track,
													position,
												),
											}),
										),
									]}
									onChange={setSubtitleIndex}
									ariaLabel="Subtitles"
									className={FIELD_CLASS}
								/>
							</div>
						)}
						{session?.video && qualityOptions.length > 1 && (
							<div className="w-48 flex items-center gap-1">
								<MonitorPlay className="w-5 h-5 text-white shrink-0" />
								<SelectDropdown
									value={qualityChoice}
									options={qualityOptions}
									onChange={(value) => {
										const height =
											value === ORIGINAL_QUALITY
												? null
												: value;
										partyQuality.noteChoice(height);
										chooseHeight(height);
									}}
									ariaLabel="Quality"
									className={FIELD_CLASS}
								/>
							</div>
						)}
						{session && session.audioTracks.length > 1 && (
							<div className="w-48 flex items-center gap-1">
								<Music2 className="w-5 h-5 text-white shrink-0" />
								<SelectDropdown
									value={
										session.selectedAudioIndex ??
										session.audioTracks[0].index
									}
									options={session.audioTracks.map(
										(track, position) => ({
											value: track.index,
											label: audioTrackLabel(
												track,
												position,
											),
										}),
									)}
									onChange={(index) =>
										void openSession({
											audioStreamIndex: index,
										})
									}
									ariaLabel="Audio track"
									className={FIELD_CLASS}
								/>
							</div>
						)}
						<button
							onClick={toggleFullscreen}
							className={CONTROL_BUTTON_CLASS}
							aria-label={
								fullscreen ? "Exit full screen" : "Full screen"
							}
						>
							{fullscreen ? (
								<Minimize className="w-5 h-5" />
							) : (
								<Maximize className="w-5 h-5" />
							)}
						</button>
					</div>
				</div>
			</div>

			{panelOpen && (
				<PartyPanel
					room={room}
					onClose={() => setPanelOpen(false)}
					guestToken={guestToken}
					onInsetChange={setPanelInset}
				/>
			)}
		</div>
	);
}
