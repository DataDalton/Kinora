"use client";

import dynamic from "next/dynamic";
import {
	useCallback,
	useContext,
	useEffect,
	useRef,
	useState,
	useSyncExternalStore,
	type PointerEvent as ReactPointerEvent,
	type ReactNode,
} from "react";
import { QueryClientContext, type QueryClient } from "@tanstack/react-query";
import {
	AlertCircle,
	ArrowLeft,
	Captions,
	CaptionsOff,
	Ellipsis,
	FastForward,
	Headphones,
	Loader2,
	Maximize,
	Minimize,
	MonitorUp,
	Moon,
	RefreshCw,
	RotateCcw,
	RotateCw,
	Settings,
	SkipForward,
	Volume1,
	Volume2,
	VolumeX,
} from "lucide-react";
import SeekBar from "./SeekBar";
import type { AdaptiveState, HdrModeChoice } from "./QualityMenu";
import { SkipButton, StillWatchingPrompt, UpNextCard } from "./EpisodeOverlays";
import { useEpisodeFlow } from "./useEpisodeFlow";
import { useFileHealthReports } from "./useFileHealthReports";
import {
	isPartialSession,
	nextReadableBytes,
	usePartialPlayback,
	usePartialSwitch,
} from "./usePartialPlayback";
import type { PartialReadiness } from "@/lib/api/libraryTieIns";
import { ActionFeedbackOverlay, useActionFeedback } from "./ActionFeedback";
import {
	FADE_CLASS,
	fadeStyle,
	PLAYER_FADE_CSS,
	useHeldValue,
	usePresence,
} from "./usePresence";
import PlayPauseIcon from "./PlayPauseIcon";
import { readStatsSetting, storeStatsSetting } from "./statsSetting";
import { useSubtitles } from "./useSubtitles";
import { useSubtitleDrag } from "./useSubtitleDrag";
import { useModalDismiss } from "@/hooks/useModalDismiss";
import { useMusicPlayer } from "./MusicPlayerContext";
import {
	checkPlaybackSession,
	describePlaybackError,
	saveShowPreferences,
	stopPlaybackSession,
	type SessionMediaType,
	type PlaybackNextItem,
	type PlaybackSession,
	type PlaybackSubtitleTrack,
	type ShowPreferencesUpdate,
} from "@/lib/api/playback";
import {
	openWithSubtitle,
	subtitleChoiceOf,
	type OpenedSession,
	type SubtitleChoice,
} from "@/lib/playback/subtitleChoice";
import {
	isServerFailure,
	isServerUnreachable,
	RECONNECTING_MESSAGE,
	StreamReconnect,
	UNREACHABLE_MESSAGE,
} from "@/lib/playback/reconnect";
import {
	CUE_TARGET_ATTRIBUTE,
	SUBTITLE_CENTER_PERCENT,
} from "@/lib/playback/subtitles/style";
import {
	clampOffset,
	formatOffset,
	OFFSET_NUDGE_MS,
} from "@/lib/playback/subtitles/offset";
import {
	isClientRendered,
	vttUrlOf,
	type SubtitleRenderMode,
} from "@/lib/playback/subtitles/tracks";
import {
	detectCapabilities,
	type DeviceCapabilities,
} from "@/lib/playback/capabilities";
import {
	attachStream,
	preloadHls,
	type LevelControl,
	type StreamStatsSource,
} from "@/lib/playback/attachStream";
import {
	mediaPosition,
	startSessionReporting,
	type SessionReporter,
} from "@/lib/playback/sessionReporter";
import { clamp, formatTimecode } from "@/lib/playback/time";
import { PLAYBACK_SPEEDS, speedLabel } from "@/lib/playback/labels";
import { useVolumeSetting, volumeStore } from "@/lib/playback/volumeStore";
import { useIsHydrated } from "@/lib/useIsHydrated";
import PlayOnButton from "@/components/remote/PlayOnButton";
import { getActiveCast, subscribeActiveCast } from "@/lib/remote/cast";
import {
	applyMediaPlayback,
	useRemoteVideoSource,
} from "@/lib/remote/usePlayerSources";
import PartyExtras from "@/components/party/PartyExtras";
import { usePartyQuality } from "@/components/party/usePartyQuality";
import { partyQualityOfHeight } from "@/lib/party/quality";
import type { PartyRoom } from "@/lib/party/room";
import { useOptionalPermissions } from "@/contexts/PermissionContext";
import {
	CLIP_PERMISSION,
	getCinemaTrailers,
	type CinemaTrailer,
	type VideoMediaType,
} from "@/lib/api/playerExtras";
import { ACTIVE_PROFILE_QUERY_KEY, getActiveProfile } from "@/lib/api/watch";
import { usableMarkers } from "@/lib/playback/markers";
import { sleepLabel } from "@/lib/playback/sleepTimer";
import SecondSubtitle from "./SecondSubtitle";
import { useAmbientLight } from "./useAmbientLight";
import { useSleepTimer } from "./useSleepTimer";
import { useVideoMediaSession } from "./useVideoMediaSession";
import { usePlayerSettings } from "./usePlayerSettings";
import type { MoreView } from "./PlayerMenus";
import { levelingGainDb } from "@/lib/api/playerSettings";
import { VideoAudioGraph } from "@/lib/playback/videoAudioGraph";
import { aspectStyle, pictureFilter } from "@/lib/playback/picture";
import { frameRateOf, stepFrame } from "@/lib/playback/frameStep";
import { downloadScreenshot, takeScreenshot } from "@/lib/api/screenshots";
import { apiErrorMessage } from "@/lib/apiError";
import { refreshWatchState } from "@/lib/api/watchState";
import { withCleanup } from "@/lib/withCleanup";

// Panels and overlays that open on request. Their code loads apart from the player, and
// preloadPanels fetches it once the player is idle so the first open does not wait.
const loadMenus = () => import("./PlayerMenus");
const panelLoaders = [
	() => import("./PlayerSettingsPanel"),
	() => import("./StreamInfoPanel"),
	() => import("./SubtitleMenu"),
	() => import("./StatsOverlay"),
	() => import("./BookmarksPanel"),
	() => import("./ClipPanel"),
	loadMenus,
] as const;
const PlayerSettingsPanel = dynamic(panelLoaders[0], { ssr: false });
const StreamInfoPanel = dynamic(panelLoaders[1], { ssr: false });
const SubtitleMenu = dynamic(panelLoaders[2], { ssr: false });
const StatsOverlay = dynamic(panelLoaders[3], { ssr: false });
const BookmarksPanel = dynamic(panelLoaders[4], { ssr: false });
const ClipPanel = dynamic(panelLoaders[5], { ssr: false });
const MoreMenu = dynamic(() => loadMenus().then((menus) => menus.MoreMenu), {
	ssr: false,
});
const WatchElsewhereMenu = dynamic(
	() => loadMenus().then((menus) => menus.WatchElsewhereMenu),
	{ ssr: false },
);
const ShortcutsPanel = dynamic(
	() => loadMenus().then((menus) => menus.ShortcutsPanel),
	{ ssr: false },
);
const PlayerContextMenu = dynamic(
	() => loadMenus().then((menus) => menus.PlayerContextMenu),
	{ ssr: false },
);
// Trailers play before a movie only when the profile turned them on.
const CinemaPreroll = dynamic(() => import("./CinemaPreroll"), { ssr: false });

function preloadPanels(): () => void {
	const load = () => {
		for (const loader of panelLoaders) void loader().catch(() => {});
	};
	if (typeof window.requestIdleCallback === "function") {
		const handle = window.requestIdleCallback(load);
		return () => window.cancelIdleCallback(handle);
	}
	const timer = window.setTimeout(load, 0);
	return () => window.clearTimeout(timer);
}

export interface VideoPlayerProps {
	mediaType: SessionMediaType;
	mediaId: number;
	fileId?: number;
	// Start position from the address, which wins over the saved resume point.
	startOverride?: number;
	onExit: () => void;
	onNext: (next: PlaybackNextItem) => void;
	// Plays after this video in place of the server's next episode, for queued lists. In a
	// party it is what the party plays next, and the server's next episode is not used.
	nextOverride?: PlaybackNextItem | null;
	// The watch party this player is part of. The party keeps the video in step with the others.
	party?: PartyRoom | null;
	// Opens a party the viewer just started from this player. Without it no party can start here.
	onPartyStarted?: (partyId: number) => void;
	// Plays the item's release while it is still downloading, then the imported file.
	whileDownloading?: boolean;
}

// The stream options picked in the menus, sent with each new session.
export interface StreamRequest {
	audioStreamIndex?: number;
	maxHeight?: number;
	hdrMode?: HdrModeChoice;
	// Listen mode, the audio without the picture.
	audioOnly?: boolean;
	// The version picked in the settings panel, in place of the one the page opened with.
	fileId?: number;
	// Remember the picked version for the movie, or for the show of an episode.
	rememberVersion?: boolean;
}

const SKIP_SECONDS = 10;
const VOLUME_STEP = 0.05;
// Time without pointer or key input before the controls fade during playback.
const CONTROLS_HIDE_MS = 3000;
// Time the subtitle delay notice stays after a [ or ] key press.
const OFFSET_NOTICE_MS = 1500;
// Time a screenshot notice stays, long enough to read a failure.
const SCREENSHOT_NOTICE_MS = 4000;
// A second tap on the same side within this time seeks, on touch screens.
const DOUBLE_TAP_MS = 300;
// A touch held on the picture this long plays at HOLD_SPEED_RATE until it lifts.
const HOLD_SPEED_MS = 500;
const HOLD_SPEED_RATE = 2;
// A touch that moves further than this before the hold begins is a drag, and never a hold.
const HOLD_MOVE_PX = 10;
// Mouse events browsers send after a touch within this time are ignored.
const TOUCH_MOUSE_MS = 800;
// Space kept above the second subtitle while the top bar shows.
const SECOND_SUBTITLE_TOP_INSET = 96;
// Length of the controls' fade and slide.
const CONTROLS_FADE_MS = 300;
// How long playback may wait for data after a seek or underrun before the spinner shows.
const STALL_GRACE_MS = 600;
// Shortest time between two automatic renewals of an expired session, so a session that
// keeps failing shows its error instead of renewing in a loop.
const SESSION_RENEW_GAP_MS = 60_000;
// Shortest time between two automatic restarts after the browser gave up decoding, so a
// stream it cannot decode at all shows its error instead of restarting in a loop.
const DECODE_RESTART_GAP_MS = 60_000;

type TapZone = "left" | "middle" | "right";

function noActiveCast() {
	return null;
}

type Panel =
	| "settings"
	| "info"
	| "subtitles"
	| "bookmarks"
	| "clip"
	| "more"
	| "elsewhere"
	| "shortcuts"
	| "context"
	| null;

// Remembers listen mode for this tab, so the next episode keeps playing without its picture.
const LISTEN_STORAGE_KEY = "kinora.player.listen";

function readListenMode(): boolean {
	try {
		return sessionStorage.getItem(LISTEN_STORAGE_KEY) === "1";
	} catch {
		return false;
	}
}

function storeListenMode(listen: boolean): void {
	try {
		if (listen) sessionStorage.setItem(LISTEN_STORAGE_KEY, "1");
		else sessionStorage.removeItem(LISTEN_STORAGE_KEY);
	} catch {
		// Without storage listen mode lasts for this item only.
	}
}

type CinemaState =
	| { state: "checking" }
	| { state: "playing"; trailers: CinemaTrailer[] }
	| { state: "done" };

const SUBTITLE_DRAWING_LABELS: Record<SubtitleRenderMode, string> = {
	vtt: "Text track in the browser",
	ass: "Styled subtitles with JASSUB",
	pgs: "Picture subtitles with libpgs",
	burn: "Drawn into the video by the server",
};

// Fullscreen covers the whole document so menus opened in portals stay visible.
function fullscreenElement(): Element | null {
	return (
		document.fullscreenElement ??
		(document as Document & { webkitFullscreenElement?: Element })
			.webkitFullscreenElement ??
		null
	);
}

// The trailers to play before a movie, as many as the active profile asks for.
async function prepareCinema(
	queryClient: QueryClient,
	mediaId: number,
): Promise<CinemaState> {
	const profile = await queryClient.fetchQuery({
		queryKey: ACTIVE_PROFILE_QUERY_KEY,
		queryFn: getActiveProfile,
		staleTime: 60_000,
	});
	const trailers =
		profile && profile.cinemaTrailers > 0
			? await getCinemaTrailers(mediaId)
			: [];
	return trailers.length > 0
		? { state: "playing", trailers }
		: { state: "done" };
}

function isTypingTarget(target: EventTarget | null): boolean {
	if (!(target instanceof HTMLElement)) return false;
	return (
		target.isContentEditable ||
		["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName)
	);
}

function bufferedEndAround(video: HTMLVideoElement): number {
	const { buffered, currentTime } = video;
	for (let index = 0; index < buffered.length; index++) {
		if (
			buffered.start(index) <= currentTime + 0.5 &&
			buffered.end(index) >= currentTime
		)
			return buffered.end(index);
	}
	return currentTime;
}

// Copies text, falling back to a hidden field where the clipboard API is missing, such as
// on a plain http address. Returns false when neither works.
async function copyToClipboard(text: string): Promise<boolean> {
	try {
		await navigator.clipboard.writeText(text);
		return true;
	} catch {
		const field = document.createElement("textarea");
		field.value = text;
		field.setAttribute("readonly", "");
		field.style.position = "fixed";
		field.style.opacity = "0";
		document.body.appendChild(field);
		field.select();
		try {
			return document.execCommand("copy");
		} catch {
			return false;
		} finally {
			field.remove();
		}
	}
}

// The custom property menus read to open above the seek bar.
const MENU_BOTTOM_PROPERTY: string = "--player-menu-bottom";

const CONTROL_BUTTON_CLASS =
	"p-2 rounded-full text-white hover:bg-white/20 transition cursor-pointer disabled:opacity-50";

// The rewind or forward arrow with the number of seconds it skips written inside.
function SkipSecondsIcon({
	seconds,
	forward,
}: {
	seconds: number;
	forward: boolean;
}) {
	const Arrow = forward ? RotateCw : RotateCcw;
	return (
		<span
			className="relative inline-flex items-center justify-center w-6 h-6"
			aria-hidden="true"
		>
			<Arrow className="absolute inset-0 w-6 h-6" />
			<span
				className="font-semibold"
				style={{ fontSize: 9, lineHeight: 1, marginTop: 1 }}
			>
				{seconds}
			</span>
		</span>
	);
}

// The volume level as a track filled up to the level in the accent colour, like the seek
// bar. A transparent range input on top takes the pointer and the arrow keys.
function VolumeSlider({
	level,
	onChange,
}: {
	level: number;
	onChange: (level: number) => void;
}) {
	const [focusRing, setFocusRing] = useState(false);
	const percent = clamp(level, 0, 1) * 100;
	return (
		<div
			className="hidden md:flex relative items-center w-20 h-6 rounded-full"
			style={{
				boxShadow: focusRing
					? "0 0 0 2px var(--color-primary)"
					: undefined,
			}}
			data-testid="volume-slider"
		>
			<div
				className="absolute left-0 right-0 h-1.5 rounded-full overflow-hidden"
				style={{ backgroundColor: "rgb(255 255 255 / 0.25)" }}
			>
				<div
					className="h-full bg-primary"
					style={{ width: `${percent}%` }}
					data-testid="volume-fill"
				/>
			</div>
			<div
				className="absolute w-3 h-3 rounded-full bg-primary shadow-lg pointer-events-none"
				style={{
					left: `calc(${percent}% - ${(percent / 100) * 12}px)`,
				}}
			/>
			<input
				type="range"
				min="0"
				max="1"
				step="0.01"
				value={level}
				onChange={(event) => onChange(parseFloat(event.target.value))}
				onFocus={(event) =>
					setFocusRing(event.currentTarget.matches(":focus-visible"))
				}
				onBlur={() => setFocusRing(false)}
				aria-label="Volume"
				aria-valuetext={`${Math.round(percent)}%`}
				className="absolute inset-0 w-full h-full opacity-0 cursor-pointer"
			/>
		</div>
	);
}

// A full size layer that fades and slides with a menu. While closing it is hidden from
// assistive technology and ignores input.
function FadeLayer({
	open,
	visible,
	children,
}: {
	open: boolean;
	visible: boolean;
	children: ReactNode;
}) {
	return (
		<div
			className={`${FADE_CLASS} absolute inset-0`}
			style={fadeStyle(visible, 0, 12)}
			aria-hidden={open ? undefined : true}
			inert={!open}
		>
			{children}
		</div>
	);
}

export default function VideoPlayer({
	mediaType,
	mediaId,
	fileId,
	startOverride,
	onExit,
	onNext,
	nextOverride = null,
	party = null,
	onPartyStarted,
	whileDownloading = false,
}: VideoPlayerProps) {
	const videoRef = useRef<HTMLVideoElement>(null);
	// Plays the audio options through Web Audio. The element stays out of it at the defaults.
	const [audioGraph] = useState(() => new VideoAudioGraph());
	// Play and pause for remote commands and handoffs, reading the element when they run.
	const playVideo = useCallback(
		() => applyMediaPlayback(videoRef.current, "play"),
		[],
	);
	const pauseVideo = useCallback(
		() => applyMediaPlayback(videoRef.current, "pause"),
		[],
	);
	const reporterRef = useRef<SessionReporter | null>(null);
	const capabilitiesRef = useRef<DeviceCapabilities | null>(null);
	// The variants of an adaptive stream, kept with the session they belong to.
	const [adaptiveState, setAdaptiveState] = useState<
		(AdaptiveState & { playSessionId: string }) | null
	>(null);
	const levelControlRef = useRef<LevelControl | null>(null);
	// Live figures of the hls.js stream, read by the stats overlay.
	const statsSourceRef = useRef<StreamStatsSource | null>(null);
	// Increments for every session request, so a slow response for an older request is
	// discarded instead of replacing a newer session.
	const requestSeqRef = useRef(0);
	const hideTimerRef = useRef<number | null>(null);

	const [session, setSession] = useState<PlaybackSession | null>(null);
	const sessionRef = useRef<PlaybackSession | null>(null);
	// The subtitle picked during this item, or null while the server's own pick shows.
	const subtitleChoiceRef = useRef<SubtitleChoice | null>(null);
	const [request, setRequest] = useState<StreamRequest>({});
	// The file playing, from a version picked in the player or the page's address.
	const playingFileId = request.fileId ?? fileId;
	const [loading, setLoading] = useState(true);
	const [errorMessage, setErrorMessage] = useState<string | null>(null);
	const [playing, setPlaying] = useState(false);
	// True once playback has waited for data past the grace period, which shows the spinner.
	const [stalled, setStalled] = useState(false);
	const [ended, setEnded] = useState(false);
	// Set when the sleep timer paused playback, until it plays again.
	const [sleepNotice, setSleepNotice] = useState(false);
	// In a party the host's player shows what the party plays next, and the others follow the
	// host, so their players offer no next item of their own.
	const nextItem = party
		? party.isHost && mediaType !== "track"
			? nextOverride
			: null
		: (nextOverride ?? session?.next ?? null);
	const [currentTime, setCurrentTime] = useState(0);
	const [mediaDuration, setMediaDuration] = useState(0);
	const [bufferedEnd, setBufferedEnd] = useState(0);
	const [playbackRate, setPlaybackRate] = useState(1);
	const [textSubtitleIndex, setTextSubtitleIndex] = useState<number | null>(
		null,
	);
	// The last text subtitle shown, restored by the subtitle shortcut.
	const [lastTextSubtitle, setLastTextSubtitle] = useState<number | null>(
		null,
	);
	// Holds the canvas that ASS and PGS subtitles draw on.
	const subtitleOverlayRef = useRef<HTMLDivElement>(null);
	const offsetNoticeTimerRef = useRef<number | null>(null);
	const [offsetNotice, setOffsetNotice] = useState<string | null>(null);
	// Shows a track that a download or a sync just added.
	const showAddedTrack = useCallback((track: PlaybackSubtitleTrack) => {
		if (!isClientRendered(track)) return;
		subtitleChoiceRef.current = subtitleChoiceOf(sessionRef.current, track);
		setTextSubtitleIndex(track.index);
		setLastTextSubtitle(track.index);
	}, []);
	const [controlsVisible, setControlsVisible] = useState(true);
	const [scrubbing, setScrubbing] = useState(false);
	const [panel, setPanel] = useState<Panel>(null);
	const controlsShown =
		controlsVisible || !playing || panel !== null || scrubbing || ended;
	// Height of the bottom controls, which grow a second line on narrow screens, so the
	// subtitles, the skip buttons and the next episode card stay above them.
	const bottomBarRef = useRef<HTMLDivElement>(null);
	const [bottomBarHeight, setBottomBarHeight] = useState(0);
	// Width the open watch party panel covers at the right, kept clear by the top and bottom bars.
	const [partyPanelInset, setPartyPanelInset] = useState(0);
	useEffect(() => preloadPanels(), []);
	useEffect(() => {
		const bar = bottomBarRef.current;
		if (!bar || typeof ResizeObserver === "undefined") return;
		const observer = new ResizeObserver(() =>
			setBottomBarHeight(bar.offsetHeight),
		);
		observer.observe(bar);
		return () => observer.disconnect();
	}, []);
	// For a file still downloading, the bytes the subtitles inside it are read from. Starts at
	// what the session's links name and grows as the download goes on.
	const partialInfo = isPartialSession(session)
		? (session as PlaybackSession & { partial: PartialReadiness }).partial
		: null;
	const [readable, setReadable] = useState<{
		sessionId: string | null;
		bytes: number | null;
	}>({ sessionId: null, bytes: null });
	const readableBytes =
		session && readable.sessionId === session.playSessionId
			? readable.bytes
			: null;
	const followSubtitleBytes = useCallback(
		(available: number) => {
			if (!session || !partialInfo) return;
			const loaded = readableBytes ?? partialInfo.subtitleBytes ?? 0;
			const next = nextReadableBytes(loaded, available, partialInfo.size);
			if (next !== loaded)
				setReadable({ sessionId: session.playSessionId, bytes: next });
		},
		[session, partialInfo, readableBytes],
	);
	const subtitles = useSubtitles({
		bottomClearancePx: controlsShown ? bottomBarHeight : 0,
		readableBytes,
		videoRef,
		overlayRef: subtitleOverlayRef,
		session,
		mediaType,
		mediaId,
		fileId: playingFileId,
		activeIndex: textSubtitleIndex,
		onTrackReady: showAddedTrack,
	});
	const subtitleTracks = subtitles.tracks;
	// Text subtitles can be dragged around on the picture. The style saves once the
	// drag settles, the way its height slider does.
	const subtitleStyle = subtitles.style;
	const saveSubtitleStyle = subtitles.saveStyle;
	const subtitleDrag = useSubtitleDrag({
		videoRef,
		enabled: subtitles.renderMode === "vtt" && textSubtitleIndex !== null,
		style: subtitleStyle,
		clearancePx: controlsShown ? bottomBarHeight : 0,
		onPlace: (positionPercent, horizontalPercent) =>
			void saveSubtitleStyle({
				...subtitleStyle,
				positionPercent,
				horizontalPercent,
			}),
	});
	const [isFullscreen, setIsFullscreen] = useState(false);
	const hydrated = useIsHydrated();
	const pipAvailable =
		hydrated &&
		(document as Document & { pictureInPictureEnabled?: boolean })
			.pictureInPictureEnabled === true;
	const [inPictureInPicture, setInPictureInPicture] = useState(false);
	// The cast session of this browser, shown on the Watch elsewhere button.
	const activeCast = useSyncExternalStore(
		subscribeActiveCast,
		getActiveCast,
		noActiveCast,
	);
	const { volume, muted } = useVolumeSetting();
	const musicPlayer = useMusicPlayer();
	// The brief notice in the middle of the picture after volume and speed changes.
	const feedback = useActionFeedback();
	const { showVolume, showSpeed } = feedback;
	const surfaceRef = useRef<HTMLDivElement>(null);
	const tapRef = useRef<{ at: number; zone: TapZone } | null>(null);
	const tapTimerRef = useRef<number | null>(null);
	// Holding a finger on the picture plays faster until it lifts. The timer runs while a
	// touch waits to become a hold, and the ref keeps where it began and the speed to return to.
	const [holdSpeed, setHoldSpeed] = useState(false);
	const holdTimerRef = useRef<number | null>(null);
	const holdRef = useRef({ x: 0, y: 0, active: false, rate: 1 });
	useEffect(
		() => () => {
			if (holdTimerRef.current !== null)
				window.clearTimeout(holdTimerRef.current);
		},
		[],
	);
	const lastTouchAtRef = useRef(0);

	const duration = session?.duration || mediaDuration;
	const adaptive =
		adaptiveState && adaptiveState.playSessionId === session?.playSessionId
			? adaptiveState
			: null;
	// The height picked in the quality menu, a pinned variant or the stream's tallest, or
	// null for automatic and the original.
	const pinnedHeight =
		adaptive?.pinnedLevel != null
			? (adaptive.levels.find(
					(level) => level.index === adaptive.pinnedLevel,
				)?.height ?? null)
			: null;
	const chosenHeight = pinnedHeight ?? request.maxHeight ?? null;
	// Starts a stream at another height. Set once changeStream exists further down.
	const changeHeightRef = useRef<(height: number | null) => void>(() => {});
	const partyQuality = usePartyQuality(party, {
		chosenHeight,
		sourceHeight: session?.video?.height ?? null,
		applyHeight: (height) => changeHeightRef.current(height),
	});
	const partyStartHeight = partyQuality.startHeight;
	// In a party, the end of the item is reported to the party, which moves on or starts the
	// countdown to its end.
	const partyRef = useRef(party);
	useEffect(() => {
		partyRef.current = party;
	}, [party]);

	// Opens a session for the current item and replaces the one playing. The attach effect
	// below stops the previous session once the new one is in place. Callers show the
	// loading state themselves.
	// While the stream is down and the server is asked again, the picture keeps playing what it
	// has buffered and a notice says so.
	const [reconnecting, setReconnecting] = useState(false);
	const reconnectRef = useRef<StreamReconnect | null>(null);
	const reconnectNowRef = useRef<() => void>(() => {});
	useEffect(() => {
		const reconnect = new StreamReconnect(() => reconnectNowRef.current());
		reconnectRef.current = reconnect;
		return () => {
			reconnect.cancel();
			reconnectRef.current = null;
		};
	}, []);
	const stopReconnecting = useCallback(() => {
		reconnectRef.current?.cancel();
		setReconnecting(false);
	}, []);
	// Plans the next attempt, or shows the message once there have been enough.
	const reconnectLater = useCallback(
		(serverAnswered: boolean, message: string) => {
			const planned =
				reconnectRef.current?.schedule(serverAnswered) === true;
			setReconnecting(planned);
			setLoading(false);
			if (!planned) setErrorMessage(message);
		},
		[],
	);
	const partialPlayback = usePartialPlayback(whileDownloading);
	const createSession = partialPlayback.createSession;
	const openSession = useCallback(
		async (nextRequest: StreamRequest, startPosition?: number) => {
			const seq = ++requestSeqRef.current;
			const sessionRequest = {
				mediaType,
				mediaId,
				...(fileId !== undefined ? { fileId } : {}),
				...(startPosition !== undefined ? { startPosition } : {}),
				...nextRequest,
			};
			// Later restarts keep the version without storing the choice again.
			const { rememberVersion: _remembered, ...kept } = nextRequest;
			const choice = subtitleChoiceRef.current;
			const expectedFileId =
				sessionRequest.fileId ?? sessionRef.current?.fileId;
			const discard = (unused: PlaybackSession) => {
				stopPlaybackSession(
					unused.playSessionId,
					unused.startPosition,
				).catch(() => {});
			};
			const openWith = (
				capabilities: DeviceCapabilities,
				subtitleStreamIndex?: number | null,
			) =>
				createSession({
					...sessionRequest,
					...(subtitleStreamIndex !== undefined
						? { subtitleStreamIndex }
						: {}),
					capabilities,
				});
			const show = (opened: OpenedSession) => {
				if (seq !== requestSeqRef.current) {
					discard(opened.session);
					return;
				}
				if (subtitleChoiceRef.current === choice)
					subtitleChoiceRef.current = opened.choice;
				reconnectRef.current?.opened();
				setReconnecting(false);
				setRequest(kept);
				setEnded(false);
				setSession(opened.session);
				setTextSubtitleIndex(opened.drawnIndex);
				if (opened.drawnIndex !== null)
					setLastTextSubtitle(opened.drawnIndex);
			};
			const fail = (error: unknown) => {
				if (seq !== requestSeqRef.current) return;
				if (sessionRef.current && isServerUnreachable(error)) {
					setRequest(kept);
					reconnectLater(false, UNREACHABLE_MESSAGE);
					return;
				}
				if (reconnectRef.current?.failing && isServerFailure(error)) {
					setRequest(kept);
					reconnectLater(true, describePlaybackError(error));
					return;
				}
				setReconnecting(false);
				setErrorMessage(describePlaybackError(error));
				setLoading(false);
			};
			try {
				if (capabilitiesRef.current === null)
					capabilitiesRef.current = await detectCapabilities();
				const capabilities = capabilitiesRef.current;
				const opened = await openWithSubtitle(
					(subtitleStreamIndex) =>
						openWith(capabilities, subtitleStreamIndex),
					discard,
					choice,
					expectedFileId,
				);
				show(opened);
			} catch (error) {
				fail(error);
			}
		},
		[mediaType, mediaId, fileId, createSession, reconnectLater],
	);
	usePartialSwitch(
		partialPlayback,
		session,
		() => void openSession(request, videoRef.current?.currentTime),
		followSubtitleBytes,
	);
	useFileHealthReports(videoRef, session);

	// Makes any session request still in flight discard its answer.
	const abandonPendingRequests = useCallback(() => {
		requestSeqRef.current++;
	}, []);

	// A stream that stops loading because its session expired, such as after the tab slept
	// past the session's lifetime, continues in a new session at the same position. A session
	// that a watch limit or an administrator ended shows the reason. A lost connection or a
	// server that restarts is tried again with growing waits, and so is a stream that stops
	// while the server still answers.
	const renewedAtRef = useRef(0);
	const decodeRestartAtRef = useRef(0);
	// Opens a new session at the given position with the request of the latest render.
	const keepPausedRef = useRef(false);
	const wantsPlayRef = useRef(true);
	const restartStreamRef = useRef<(position?: number) => void>(() => {});
	const recoverStreamRef = useRef<
		(
			failed: PlaybackSession,
			message: string,
			// Whether to try again although the server answers that the session is open.
			retryAnswered: boolean,
		) => void
	>(() => {});
	// Plays the next part of an episode split over several files from its start.
	const playNextPartRef = useRef<(partFileId: number) => void>(() => {});
	useEffect(() => {
		playNextPartRef.current = (partFileId) => {
			setLoading(true);
			void openSession({ ...request, fileId: partFileId }, 0);
		};
	}, [openSession, request]);
	useEffect(() => {
		sessionRef.current = session;
		restartStreamRef.current = (position) => {
			setLoading(true);
			setErrorMessage(null);
			void openSession(request, position);
		};
		const positionIn = (failed: PlaybackSession) => {
			const video = videoRef.current;
			// A stream that never loaded has not reached its start position yet.
			return video && (video.currentTime > 0 || video.readyState > 0)
				? video.currentTime
				: failed.startPosition;
		};
		reconnectNowRef.current = () => {
			if (!session) return;
			keepPausedRef.current = !wantsPlayRef.current;
			void openSession(request, positionIn(session));
		};
		recoverStreamRef.current = (failed, message, retryAnswered) => {
			const position = positionIn(failed);
			void checkPlaybackSession(failed.playSessionId, position).then(
				(check) => {
					if (sessionRef.current !== failed) return;
					const now = Date.now();
					if (
						check.kind === "expired" &&
						now - renewedAtRef.current >= SESSION_RENEW_GAP_MS
					) {
						renewedAtRef.current = now;
						setLoading(true);
						setErrorMessage(null);
						void openSession(request, position);
						return;
					}
					if (check.kind === "unreachable") {
						reconnectLater(false, UNREACHABLE_MESSAGE);
						return;
					}
					if (check.kind === "unknown" && retryAnswered) {
						reconnectLater(true, message);
						return;
					}
					setErrorMessage(
						check.kind === "stopped" ? check.reason : message,
					);
					setLoading(false);
				},
			);
		};
	});

	// Cinema mode plays trailers of unwatched titles before a movie started from its beginning,
	// when the profile asks for them. The first session opens once they end or are skipped.
	const queryClient = useContext(QueryClientContext);
	const [cinema, setCinema] = useState<CinemaState>(() =>
		mediaType === "movie" &&
		!party &&
		startOverride === undefined &&
		queryClient
			? { state: "checking" }
			: { state: "done" },
	);
	const cinemaChecking = cinema.state === "checking";
	useEffect(() => {
		if (!cinemaChecking || !queryClient) return;
		let active = true;
		const check = async () => {
			try {
				const next = await prepareCinema(queryClient, mediaId);
				if (active) setCinema(next);
			} catch {
				if (active) setCinema({ state: "done" });
			}
		};
		void check();
		return () => {
			active = false;
		};
	}, [cinemaChecking, queryClient, mediaId]);
	const finishCinema = useCallback(() => setCinema({ state: "done" }), []);
	const cinemaDone = cinema.state === "done";

	// Opens the first session once the device capabilities are known.
	useEffect(() => {
		if (!cinemaDone) return;
		let active = true;
		const first: StreamRequest = {
			...(mediaType !== "track" && readListenMode()
				? { audioOnly: true }
				: {}),
			// A watch party player starts at the party's quality.
			...(partyStartHeight !== null
				? { maxHeight: partyStartHeight }
				: {}),
		};
		preloadHls();
		detectCapabilities().then(
			(capabilities) => {
				capabilitiesRef.current = capabilities;
				if (active) void openSession(first, startOverride);
			},
			() => {
				if (active) void openSession(first, startOverride);
			},
		);
		return () => {
			active = false;
			abandonPendingRequests();
		};
	}, [
		openSession,
		startOverride,
		abandonPendingRequests,
		cinemaDone,
		mediaType,
		partyStartHeight,
	]);

	// Video playback ends the music session, which reports its final position. Music stays
	// stopped until it is played again.
	const stopMusicSession = musicPlayer.stopSession;
	useEffect(() => {
		stopMusicSession();
	}, [stopMusicSession]);

	// Points the video at the session's stream and reports its progress. Cleanup ends the
	// session before the stream is detached, so the stop call carries the last position.
	useEffect(() => {
		const video = videoRef.current;
		if (!session || !video) return;
		let cancelled = false;
		let detach: (() => void) | null = null;
		const reporter = startSessionReporting(video, session, {
			onLimitReached: (reason) => {
				setErrorMessage(reason);
				setLoading(false);
			},
			// Continue Watching and every progress bar show the new position from here on.
			onSaved: () => {
				if (queryClient) refreshWatchState(queryClient);
			},
		});
		reporterRef.current = reporter;
		statsSourceRef.current = null;
		audioGraph.prepareSource(video, session.streamUrl);
		// A stream that reconnects while paused stays paused. A party decides for itself.
		if (!partyRef.current) video.autoplay = !keepPausedRef.current;
		keepPausedRef.current = false;
		attachStream(video, session, {
			startPosition: session.startPosition,
			onFatalError: (message, status, kind) => {
				if (cancelled) return;
				if (status === 410 || kind === "network") {
					recoverStreamRef.current(session, message, true);
					return;
				}
				// Quick seeks can leave the decoder in a state it does not recover from. A new
				// session at the same position starts it clean, once per gap.
				const now = Date.now();
				if (
					kind === "decode" &&
					now - decodeRestartAtRef.current >= DECODE_RESTART_GAP_MS
				) {
					decodeRestartAtRef.current = now;
					restartStreamRef.current(
						mediaPosition(video, session.startPosition),
					);
					return;
				}
				setErrorMessage(message);
				setLoading(false);
			},
			onLevels: (levels, control) => {
				if (cancelled) return;
				levelControlRef.current = control;
				setAdaptiveState({
					playSessionId: session.playSessionId,
					levels,
					currentLevel: null,
					pinnedLevel: null,
				});
			},
			onLevelSwitched: (index) => {
				if (cancelled) return;
				setAdaptiveState((previous) =>
					previous ? { ...previous, currentLevel: index } : previous,
				);
			},
			onStatsSource: (source) => {
				if (!cancelled) statsSourceRef.current = source;
			},
		}).then(
			(detachStream) => {
				if (cancelled) detachStream();
				else detach = detachStream;
			},
			() => {
				if (!cancelled) {
					setErrorMessage("The player could not load the stream.");
					setLoading(false);
				}
			},
		);
		return () => {
			cancelled = true;
			reporter.stop();
			if (reporterRef.current === reporter) reporterRef.current = null;
			detach?.();
		};
	}, [session, audioGraph, queryClient]);

	// Media element events drive the visible state.
	useEffect(() => {
		const video = videoRef.current;
		if (!video) return;
		const onPlay = () => {
			wantsPlayRef.current = true;
			setPlaying(true);
			setEnded(false);
			setSleepNotice(false);
		};
		const onPause = () => {
			wantsPlayRef.current = false;
			setPlaying(false);
		};
		const onEnterPictureInPicture = () => setInPictureInPicture(true);
		const onLeavePictureInPicture = () => setInPictureInPicture(false);
		// The buffered end is kept in whole seconds, so download progress, which fires several
		// times a second even while paused, re-renders the player only when the bar moves.
		const onBuffered = () =>
			setBufferedEnd(Math.floor(bufferedEndAround(video)));
		const onTime = () => {
			setCurrentTime(video.currentTime);
			onBuffered();
		};
		const onDuration = () => {
			if (Number.isFinite(video.duration))
				setMediaDuration(video.duration);
		};
		// A seek that lands in buffered data, or loads it quickly, never shows the spinner.
		// It shows only when the element still lacks data once the grace period ends.
		let stallTimer: number | null = null;
		const clearStall = () => {
			if (stallTimer !== null) window.clearTimeout(stallTimer);
			stallTimer = null;
			setStalled(false);
		};
		const onWaiting = () => {
			if (stallTimer !== null) window.clearTimeout(stallTimer);
			stallTimer = window.setTimeout(() => {
				stallTimer = null;
				if (
					video.readyState < video.HAVE_FUTURE_DATA &&
					(video.seeking || !video.paused)
				)
					setStalled(true);
			}, STALL_GRACE_MS);
		};
		// Each new seek starts the grace period again.
		const onSeeking = () => {
			clearStall();
			onWaiting();
		};
		const clearStallIfReady = () => {
			if (video.readyState >= video.HAVE_FUTURE_DATA) clearStall();
		};
		const onReady = () => {
			clearStall();
			setLoading(false);
		};
		const onEnded = () => {
			// An episode in parts goes on with its next part instead of ending.
			const nextPart = sessionRef.current?.nextPartFileId;
			if (nextPart) {
				playNextPartRef.current(nextPart);
				return;
			}
			setPlaying(false);
			setEnded(true);
			partyRef.current?.reportFinished();
		};
		const onError = () => {
			if (!video.getAttribute("src") && !video.currentSrc) return;
			if (
				video.error &&
				video.error.code !== video.error.MEDIA_ERR_ABORTED
			) {
				const message = "This browser could not play the stream.";
				// The element hides the status of a file stream, so a load failure asks the
				// server whether the session expired.
				const current = sessionRef.current;
				if (
					current?.streamType === "file" &&
					video.error.code !== video.error.MEDIA_ERR_DECODE
				) {
					// A source the browser refuses outright is tried again only while the
					// connection was already failing.
					recoverStreamRef.current(
						current,
						message,
						video.error.code === video.error.MEDIA_ERR_NETWORK ||
							reconnectRef.current?.failing === true,
					);
					return;
				}
				setErrorMessage(message);
				setLoading(false);
			}
		};
		video.addEventListener("play", onPlay);
		video.addEventListener("playing", onReady);
		video.addEventListener("pause", onPause);
		video.addEventListener("timeupdate", onTime);
		video.addEventListener("progress", onBuffered);
		video.addEventListener("durationchange", onDuration);
		video.addEventListener("loadedmetadata", onDuration);
		video.addEventListener("waiting", onWaiting);
		video.addEventListener("seeking", onSeeking);
		video.addEventListener("seeked", clearStallIfReady);
		video.addEventListener("canplay", onReady);
		video.addEventListener("ended", onEnded);
		video.addEventListener("error", onError);
		video.addEventListener(
			"enterpictureinpicture",
			onEnterPictureInPicture,
		);
		video.addEventListener(
			"leavepictureinpicture",
			onLeavePictureInPicture,
		);
		return () => {
			video.removeEventListener("play", onPlay);
			video.removeEventListener("playing", onReady);
			video.removeEventListener("pause", onPause);
			video.removeEventListener("timeupdate", onTime);
			video.removeEventListener("progress", onBuffered);
			video.removeEventListener("durationchange", onDuration);
			video.removeEventListener("loadedmetadata", onDuration);
			video.removeEventListener("waiting", onWaiting);
			video.removeEventListener("seeking", onSeeking);
			video.removeEventListener("seeked", clearStallIfReady);
			if (stallTimer !== null) window.clearTimeout(stallTimer);
			video.removeEventListener("canplay", onReady);
			video.removeEventListener("ended", onEnded);
			video.removeEventListener("error", onError);
			video.removeEventListener(
				"enterpictureinpicture",
				onEnterPictureInPicture,
			);
			video.removeEventListener(
				"leavepictureinpicture",
				onLeavePictureInPicture,
			);
		};
	}, []);

	// The sleep timer lowers the volume over its last seconds without changing the setting.
	const markersForSleep = usableMarkers(session?.markers);
	const sleepCredits = markersForSleep.find(
		(marker) =>
			marker.kind === "credits" &&
			marker.start > duration / 2 &&
			marker.start < duration,
	);
	const sleepEnd =
		duration > 0
			? sleepCredits && currentTime < sleepCredits.start
				? sleepCredits.start
				: duration
			: null;
	const sleep = useSleepTimer({
		position: currentTime,
		endPosition: sleepEnd,
		onDone: () => {
			videoRef.current?.pause();
			setSleepNotice(true);
		},
	});
	const sleepFactor = sleep.state.volumeFactor;

	// The audio and picture settings, saved to the profile or the title as they change.
	const playerSettings = usePlayerSettings(session);
	const audioSettings = playerSettings.settings.audio;
	const pictureSettings = playerSettings.settings.picture;
	const levelingDb = audioSettings.leveling
		? levelingGainDb(session?.loudness)
		: 0;
	const playingAudioTrack =
		session?.audioTracks.find(
			(track) => track.index === session.selectedAudioIndex,
		) ??
		session?.audioTracks[0] ??
		null;
	const trackChannels = playingAudioTrack?.channels ?? 2;
	const audioCopied =
		session?.method === "direct" || session?.method === "remux";
	// The volume, the sleep fade and the audio options. The graph is asked to start right
	// after a change, which follows the click that made it.
	useEffect(() => {
		const video = videoRef.current;
		if (!video) return;
		// Converted audio has at most the channels this device reported.
		const channels = audioCopied
			? trackChannels
			: Math.min(
					trackChannels,
					capabilitiesRef.current?.maxAudioChannels ?? 2,
				);
		audioGraph.apply(video, {
			audio: audioSettings,
			channels,
			levelingDb,
			volume: volume * sleepFactor,
			muted,
		});
		audioGraph.activate();
	}, [
		audioGraph,
		audioSettings,
		audioCopied,
		trackChannels,
		levelingDb,
		volume,
		muted,
		sleepFactor,
	]);
	useEffect(() => {
		const video = videoRef.current;
		const activate = () => audioGraph.activate();
		const names = ["pointerdown", "keydown"];
		for (const name of names)
			document.addEventListener(name, activate, { capture: true });
		video?.addEventListener("play", activate);
		return () => {
			for (const name of names)
				document.removeEventListener(name, activate, { capture: true });
			video?.removeEventListener("play", activate);
		};
	}, [audioGraph]);

	useEffect(() => {
		const video = videoRef.current;
		if (video) video.playbackRate = playbackRate;
	}, [playbackRate, session]);

	// Shows the chosen text subtitle and hides the others. ASS and PGS tracks draw on the
	// subtitle canvas instead, so their WebVTT versions stay hidden.
	const showingVttIndex =
		subtitles.renderMode === "vtt" ? textSubtitleIndex : null;
	// A second text subtitle along the top, for language learners. Its track stays hidden and
	// SecondSubtitle draws the current cue.
	const [secondSubtitleIndex, setSecondSubtitleIndex] = useState<
		number | null
	>(null);
	const secondTrack =
		secondSubtitleIndex === null
			? null
			: (subtitleTracks.find(
					(track) =>
						track.index === secondSubtitleIndex &&
						track.index !== textSubtitleIndex &&
						vttUrlOf(track) !== null,
				) ?? null);
	const secondTrackId = secondTrack ? `sub-${secondTrack.index}` : null;
	useEffect(() => {
		const video = videoRef.current;
		if (!video?.textTracks) return;
		const apply = () => {
			for (let index = 0; index < video.textTracks.length; index++) {
				const track = video.textTracks[index];
				track.mode =
					showingVttIndex !== null &&
					track.id === `sub-${showingVttIndex}`
						? "showing"
						: track.id === secondTrackId
							? "hidden"
							: "disabled";
			}
		};
		apply();
		video.textTracks.addEventListener?.("addtrack", apply);
		return () => video.textTracks.removeEventListener?.("addtrack", apply);
	}, [showingVttIndex, secondTrackId, session]);

	useEffect(() => {
		const onChange = () => setIsFullscreen(fullscreenElement() !== null);
		document.addEventListener("fullscreenchange", onChange);
		document.addEventListener("webkitfullscreenchange", onChange);
		return () => {
			document.removeEventListener("fullscreenchange", onChange);
			document.removeEventListener("webkitfullscreenchange", onChange);
		};
	}, []);

	const togglePlay = useCallback(() => {
		const video = videoRef.current;
		if (!video) return;
		if (video.paused || video.ended) {
			const result = video.play();
			if (result && typeof result.catch === "function")
				result.catch(() => {});
		} else {
			video.pause();
		}
	}, []);

	const seekTo = useCallback(
		(seconds: number) => {
			const video = videoRef.current;
			if (!video) return;
			const limit = duration > 0 ? duration : Number.MAX_SAFE_INTEGER;
			video.currentTime = clamp(seconds, 0, limit);
			setCurrentTime(video.currentTime);
		},
		[duration],
	);

	const showControls = useCallback(() => {
		setControlsVisible(true);
		if (hideTimerRef.current !== null)
			window.clearTimeout(hideTimerRef.current);
		hideTimerRef.current = window.setTimeout(
			() => setControlsVisible(false),
			CONTROLS_HIDE_MS,
		);
	}, []);

	// Seeks by the given seconds and shows the controls, whose seek bar and time tell where it
	// landed.
	const skip = useCallback(
		(seconds: number) => {
			const video = videoRef.current;
			if (!video) return;
			seekTo(video.currentTime + seconds);
			showControls();
		},
		[seekTo, showControls],
	);

	// A seek to a position from another device, shown on the seek bar the same way.
	const remoteSeek = useCallback(
		(seconds: number) => {
			seekTo(seconds);
			showControls();
		},
		[seekTo, showControls],
	);

	// The profile's choices for the show of this episode. Track changes are remembered for
	// the next episodes and the autoplay switch overrides the profile for this show.
	const showPreferences = session?.showPreferences ?? null;
	const showKey = showPreferences
		? `${showPreferences.showType}:${showPreferences.showId}`
		: null;
	const [autoplayChoice, setAutoplayChoice] = useState<{
		showKey: string;
		autoplay: boolean;
	} | null>(null);
	const showAutoplay =
		showKey === null
			? null
			: autoplayChoice?.showKey === showKey
				? autoplayChoice.autoplay
				: (session?.autoplayNext ??
					showPreferences?.effectiveAutoplayNext ??
					true);
	const rememberForShow = useCallback(
		(update: ShowPreferencesUpdate) => {
			if (!showPreferences) return;
			void saveShowPreferences(
				showPreferences.showType,
				showPreferences.showId,
				update,
			).catch(() => {});
		},
		[showPreferences],
	);
	const changeShowAutoplay = useCallback(
		(autoplay: boolean) => {
			if (showKey === null) return;
			setAutoplayChoice({ showKey, autoplay });
			rememberForShow({ autoplayNext: autoplay });
		},
		[showKey, rememberForShow],
	);
	const rememberAudio = useCallback(
		(index: number) => {
			const language = session?.audioTracks.find(
				(track) => track.index === index,
			)?.language;
			if (language) rememberForShow({ audioLanguage: language });
		},
		[session, rememberForShow],
	);
	const rememberSubtitle = useCallback(
		(track: PlaybackSubtitleTrack | null) => {
			if (track === null) {
				rememberForShow({ subtitle: { enabled: false } });
				return;
			}
			if (!track.language) return;
			rememberForShow({
				subtitle: {
					enabled: true,
					language: track.language,
					forced: track.forced,
					hearingImpaired: track.hearingImpaired ?? false,
				},
			});
		},
		[rememberForShow],
	);

	// Skip buttons, the next episode card and the still watching prompt.
	const episodeFlow = useEpisodeFlow({
		session,
		currentTime,
		duration,
		playing,
		ended,
		nextItem,
		seekTo,
		pause: pauseVideo,
		onNext,
		// A sleep timer that ends with this item stops the next one from starting.
		autoplay: sleep.timer?.kind === "item" ? false : showAutoplay,
	});
	// The next item's own artwork, or the series artwork of this one. A profile that hides
	// spoilers sees the series poster instead of the next episode's still.
	const upNextImage = session?.spoilerFree
		? (session.media.posterUrl ?? null)
		: (nextItem?.imageUrl ??
			session?.media.backdropUrl ??
			session?.media.posterUrl ??
			null);

	const setVolume = useCallback((value: number) => {
		const next = clamp(value, 0, 1);
		volumeStore.set({ volume: next, muted: next === 0 });
	}, []);

	// Volume keys, shown with the new level.
	const stepVolume = useCallback(
		(delta: number) => {
			const next = clamp(volumeStore.getSnapshot().volume + delta, 0, 1);
			setVolume(next);
			showVolume(next, next === 0);
		},
		[setVolume, showVolume],
	);

	const toggleMute = useCallback(() => {
		const current = volumeStore.getSnapshot();
		const next = {
			volume: current.volume === 0 ? 1 : current.volume,
			muted: !current.muted,
		};
		volumeStore.set(next);
		showVolume(next.volume, next.muted);
	}, [showVolume]);

	const changeSpeed = useCallback(
		(speed: number) => {
			setPlaybackRate(speed);
			showSpeed(speed);
		},
		[showSpeed],
	);

	// The < and > keys move one step down or up the list of speeds.
	const stepSpeed = useCallback(
		(direction: 1 | -1) => {
			const position = PLAYBACK_SPEEDS.indexOf(playbackRate);
			const next =
				position < 0
					? 1
					: PLAYBACK_SPEEDS[
							clamp(
								position + direction,
								0,
								PLAYBACK_SPEEDS.length - 1,
							)
						];
			changeSpeed(next);
		},
		[playbackRate, changeSpeed],
	);

	// The stats overlay, remembered in this browser.
	// The overlay needs a session, which the server render never has, so reading storage
	// here can't make the first client render differ from it.
	const [statsOpen, setStatsOpen] = useState(() =>
		typeof window === "undefined" ? false : readStatsSetting(),
	);
	const toggleStats = useCallback(() => {
		setStatsOpen((open) => {
			storeStatsSetting(!open);
			return !open;
		});
	}, []);

	// The right click menu opens at the pointer, and from the keyboard in the middle.
	const rootRef = useRef<HTMLDivElement>(null);
	const [contextAt, setContextAt] = useState({ x: 0, y: 0 });
	const openContextMenu = useCallback(
		(point: { clientX: number; clientY: number } | null) => {
			const root = rootRef.current;
			if (!root) return;
			const bounds = root.getBoundingClientRect();
			setContextAt(
				point && (point.clientX !== 0 || point.clientY !== 0)
					? {
							x: point.clientX - bounds.left,
							y: point.clientY - bounds.top,
						}
					: { x: bounds.width / 2 - 140, y: bounds.height / 3 },
			);
			setPanel("context");
		},
		[],
	);

	// The player's size, for the picture shapes that set the video's own box.
	const [playerSize, setPlayerSize] = useState({ width: 0, height: 0 });
	useEffect(() => {
		const root = rootRef.current;
		if (!root || typeof ResizeObserver === "undefined") return;
		const observer = new ResizeObserver(() =>
			setPlayerSize({
				width: root.clientWidth,
				height: root.clientHeight,
			}),
		);
		observer.observe(root);
		return () => observer.disconnect();
	}, []);

	// Loop plays the item again from the start when it ends.
	const [loop, setLoop] = useState(false);
	useEffect(() => {
		const video = videoRef.current;
		if (video) video.loop = loop;
	}, [loop, session]);

	const toggleFullscreen = useCallback(() => {
		if (fullscreenElement()) {
			void document.exitFullscreen?.().catch(() => {});
			return;
		}
		const root = document.documentElement;
		if (root.requestFullscreen) {
			void root.requestFullscreen().catch(() => {});
			return;
		}
		// iPhone Safari only puts the video element itself in full screen.
		const video = videoRef.current as
			| (HTMLVideoElement & { webkitEnterFullscreen?: () => void })
			| null;
		video?.webkitEnterFullscreen?.();
	}, []);

	// The link to this item's player, at the current position when atTime is set.
	const copyItemLink = useCallback(
		(atTime: boolean) => {
			const url = new URL(
				`/play/${mediaType}/${mediaId}`,
				window.location.origin,
			);
			if (playingFileId !== undefined)
				url.searchParams.set("file", String(playingFileId));
			if (atTime)
				url.searchParams.set(
					"t",
					String(Math.floor(videoRef.current?.currentTime ?? 0)),
				);
			return copyToClipboard(url.toString());
		},
		[mediaType, mediaId, playingFileId],
	);

	const togglePictureInPicture = useCallback(() => {
		const video = videoRef.current;
		if (!video) return;
		const doc = document as Document & {
			pictureInPictureElement?: Element | null;
			exitPictureInPicture?: () => Promise<void>;
		};
		if (doc.pictureInPictureElement) {
			void doc.exitPictureInPicture?.().catch(() => {});
		} else {
			void (
				video as HTMLVideoElement & {
					requestPictureInPicture?: () => Promise<unknown>;
				}
			)
				.requestPictureInPicture?.()
				.catch(() => {});
		}
	}, []);

	// Audio track, burned in subtitle and quality changes need a new stream from the
	// server at the current position.
	const changeStream = useCallback(
		(changes: StreamRequest) => {
			stopReconnecting();
			setLoading(true);
			setErrorMessage(null);
			void openSession(
				{ ...request, ...changes },
				videoRef.current?.currentTime ?? 0,
			);
		},
		[openSession, request, stopReconnecting],
	);
	useEffect(() => {
		changeHeightRef.current = (height) =>
			changeStream({ maxHeight: height ?? undefined });
	}, [changeStream]);

	const selectSubtitle = useCallback(
		(index: number | null) => {
			if (!session) return;
			const burnedIn = subtitleTracks.find(
				(track) =>
					track.index === session.selectedSubtitleIndex &&
					!isClientRendered(track),
			);
			const chosen =
				index === null
					? null
					: subtitleTracks.find((track) => track.index === index);
			if (index === null) rememberSubtitle(null);
			else if (chosen) rememberSubtitle(chosen);
			subtitleChoiceRef.current = subtitleChoiceOf(
				session,
				chosen ?? null,
			);
			// The server draws the chosen subtitle into the picture, or the picture carries the
			// current one and has to come without it. Either way the stream starts again.
			if ((chosen && !isClientRendered(chosen)) || burnedIn) {
				changeStream({});
				return;
			}
			setTextSubtitleIndex(chosen?.index ?? null);
			if (chosen) setLastTextSubtitle(chosen.index);
		},
		[session, subtitleTracks, changeStream, rememberSubtitle],
	);

	const toggleSubtitles = useCallback(() => {
		if (!session) return;
		if (textSubtitleIndex !== null) {
			subtitleChoiceRef.current = subtitleChoiceOf(session, null);
			setTextSubtitleIndex(null);
			rememberSubtitle(null);
			return;
		}
		const textTracks = subtitleTracks.filter(isClientRendered);
		const target =
			textTracks.find((track) => track.index === lastTextSubtitle) ??
			textTracks.find((track) => track.default) ??
			textTracks[0];
		if (target) {
			subtitleChoiceRef.current = subtitleChoiceOf(session, target);
			setTextSubtitleIndex(target.index);
			setLastTextSubtitle(target.index);
			rememberSubtitle(target);
		}
	}, [
		session,
		subtitleTracks,
		textSubtitleIndex,
		lastTextSubtitle,
		rememberSubtitle,
	]);

	// Moves the showing subtitle earlier or later and briefly shows the new delay.
	const setSubtitleOffset = subtitles.setOffset;
	const nudgeSubtitleOffset = useCallback(
		(deltaMs: number) => {
			if (textSubtitleIndex === null) return;
			const next = subtitles.offsetMs + deltaMs;
			setSubtitleOffset(textSubtitleIndex, next);
			setOffsetNotice(
				`Subtitle delay ${formatOffset(clampOffset(next))}`,
			);
			if (offsetNoticeTimerRef.current !== null)
				window.clearTimeout(offsetNoticeTimerRef.current);
			offsetNoticeTimerRef.current = window.setTimeout(
				() => setOffsetNotice(null),
				OFFSET_NOTICE_MS,
			);
		},
		[textSubtitleIndex, subtitles.offsetMs, setSubtitleOffset],
	);

	// A short notice along the top, such as the outcome of a screenshot.
	const showNotice = useCallback((text: string, durationMs: number) => {
		setOffsetNotice(text);
		if (offsetNoticeTimerRef.current !== null)
			window.clearTimeout(offsetNoticeTimerRef.current);
		offsetNoticeTimerRef.current = window.setTimeout(
			() => setOffsetNotice(null),
			durationMs,
		);
	}, []);

	// Frame step moves a paused video one frame at the stream's frame rate.
	const frameRate = frameRateOf(session?.video?.frameRate);
	const stepOneFrame = useCallback(
		(direction: 1 | -1) => {
			const video = videoRef.current;
			if (!video) return;
			stepFrame(video, direction, frameRate, (time) =>
				setCurrentTime(time),
			);
		},
		[frameRate],
	);

	// Escape closes full screen first and leaves the player after that. Popups opened on
	// top of the player take Escape before it reaches here.
	useModalDismiss({
		onClose: () => {
			if (fullscreenElement()) {
				void document.exitFullscreen?.().catch(() => {});
			} else {
				onExit();
			}
		},
	});

	// Registers this player as a play-on device and carries out commands from other devices.
	useRemoteVideoSource({
		session,
		playing,
		ended,
		currentTime,
		duration,
		volume,
		muted,
		textSubtitleIndex,
		nextItem,
		skip: episodeFlow.skipMarker
			? {
					kind: episodeFlow.skipMarker.kind,
					end: episodeFlow.skipMarker.end,
				}
			: null,
		upNext: episodeFlow.upNext
			? {
					title: episodeFlow.upNext.item.title,
					imageUrl: upNextImage,
					secondsLeft: episodeFlow.upNext.secondsLeft,
				}
			: null,
		controls: {
			// A command from another device is the viewer's own, which a party needs to know.
			play: () => {
				party?.noteUserInput();
				playVideo();
			},
			pause: () => {
				party?.noteUserInput();
				pauseVideo();
			},
			seek: (seconds) => {
				party?.noteUserInput();
				remoteSeek(seconds);
			},
			stop: onExit,
			next: onNext,
			selectAudio: (index) => {
				rememberAudio(index);
				changeStream({ audioStreamIndex: index });
			},
			selectSubtitle,
			cancelNext: episodeFlow.cancelNext,
		},
	});

	const hideControls = useCallback(() => {
		if (hideTimerRef.current !== null)
			window.clearTimeout(hideTimerRef.current);
		hideTimerRef.current = null;
		setControlsVisible(false);
	}, []);

	useEffect(
		() => () => {
			if (hideTimerRef.current !== null)
				window.clearTimeout(hideTimerRef.current);
			if (offsetNoticeTimerRef.current !== null)
				window.clearTimeout(offsetNoticeTimerRef.current);
			if (tapTimerRef.current !== null)
				window.clearTimeout(tapTimerRef.current);
		},
		[],
	);

	// Listen mode streams the audio only and keeps playing with the screen off, with lock
	// screen controls. The choice carries on to the next items in this tab.
	const listening = session?.listen === true;
	const toggleListen = useCallback(() => {
		storeListenMode(!listening);
		changeStream({ audioOnly: !listening });
	}, [listening, changeStream]);
	const playNextFromLockScreen = useCallback(() => {
		if (nextItem) onNext(nextItem);
	}, [nextItem, onNext]);
	// In a party the media keys go through the same controls, so a pause from a headset or the
	// keyboard counts as the viewer's and holds.
	const noteViewerAction = useCallback(() => party?.noteUserInput(), [party]);
	useVideoMediaSession({
		videoRef,
		session,
		enabled: listening || party !== null,
		onViewerAction: noteViewerAction,
		playing,
		currentTime,
		duration,
		onNext: nextItem ? playNextFromLockScreen : null,
	});

	// Ambient light fills the bars around the picture with its colours.
	const ambient = useAmbientLight(
		videoRef,
		session?.ambientMode === true && !listening,
		playing,
	);

	// Bookmarks and clips belong to movies and episodes, never to tracks or extras. Clips need
	// their own permission.
	const permissions = useOptionalPermissions();
	const extrasType: VideoMediaType | null =
		session &&
		session.media.mediaType !== "track" &&
		session.media.mediaType !== "extra"
			? session.media.mediaType
			: null;
	const canClip =
		permissions !== null &&
		(permissions.hasPermission(CLIP_PERMISSION) || permissions.isAdmin);
	// The position a bookmark or clip panel was opened at.
	const [panelPosition, setPanelPosition] = useState(0);
	const togglePanelAt = (target: "bookmarks" | "clip") => {
		setPanelPosition(videoRef.current?.currentTime ?? currentTime);
		setPanel(panel === target ? null : target);
	};

	const retry = () => {
		stopReconnecting();
		setLoading(true);
		setErrorMessage(null);
		const video = videoRef.current;
		void openSession(
			request,
			(video && mediaPosition(video, session?.startPosition)) ||
				undefined,
		);
	};

	// The subtitle showing, including one the server draws into the picture.
	const shownSubtitleIndex =
		subtitleTracks.find(
			(track) =>
				session !== null &&
				track.index === session.selectedSubtitleIndex &&
				!isClientRendered(track),
		)?.index ?? textSubtitleIndex;
	const subtitlesOn = shownSubtitleIndex !== null;

	// Takes a screenshot from the original file at the current position, with the showing
	// subtitle drawn in, keeps it in the user's Screenshots and downloads it.
	const [screenshotBusy, setScreenshotBusy] = useState(false);
	const screenshotOffered = !listening && mediaType !== "track";
	const captureScreenshot = async () => {
		const video = videoRef.current;
		if (!session || !video || screenshotBusy || !screenshotOffered) return;
		setScreenshotBusy(true);
		showNotice("Taking a screenshot", SCREENSHOT_NOTICE_MS);
		await withCleanup(
			async () => {
				try {
					const shot = await takeScreenshot(
						session.playSessionId,
						video.currentTime,
						subtitlesOn,
						shownSubtitleIndex,
					);
					await downloadScreenshot(shot);
					showNotice("Screenshot downloaded", OFFSET_NOTICE_MS);
				} catch (failure) {
					showNotice(
						apiErrorMessage(
							failure,
							"The screenshot could not be taken.",
						),
						SCREENSHOT_NOTICE_MS,
					);
				}
			},
			() => {
				setScreenshotBusy(false);
			},
		);
	};

	// Keyboard shortcuts. Keys typed into fields, keys a focused menu already handled, and
	// keys pressed while a player menu is open are left alone.
	const shortcutsRef = useRef<(event: KeyboardEvent) => void>(() => {});
	useEffect(() => {
		shortcutsRef.current = (event: KeyboardEvent) => {
			if (event.defaultPrevented || event.altKey || event.ctrlKey) return;
			if (event.metaKey || isTypingTarget(event.target)) return;
			if (panel !== null) return;
			const target = event.target as HTMLElement | null;
			if (target?.getAttribute?.("aria-haspopup") === "listbox") return;
			let handled = true;
			switch (event.key) {
				case " ":
				case "k":
				case "K":
					togglePlay();
					break;
				case "ArrowLeft":
					skip(-SKIP_SECONDS);
					break;
				case "ArrowRight":
					skip(SKIP_SECONDS);
					break;
				case "ArrowUp":
					stepVolume(VOLUME_STEP);
					break;
				case "ArrowDown":
					stepVolume(-VOLUME_STEP);
					break;
				case "f":
				case "F":
					toggleFullscreen();
					break;
				case "m":
				case "M":
					toggleMute();
					break;
				case "c":
				case "C":
					toggleSubtitles();
					break;
				case "[":
					nudgeSubtitleOffset(-OFFSET_NUDGE_MS);
					break;
				case "]":
					nudgeSubtitleOffset(OFFSET_NUDGE_MS);
					break;
				case "<":
					stepSpeed(-1);
					break;
				case ">":
					stepSpeed(1);
					break;
				case ",":
					stepOneFrame(-1);
					break;
				case ".":
					stepOneFrame(1);
					break;
				case "s":
				case "S":
					if (session) void captureScreenshot();
					else handled = false;
					break;
				case "i":
				case "I":
					toggleStats();
					break;
				case "?":
					setPanel("shortcuts");
					break;
				case "ContextMenu":
					openContextMenu(null);
					break;
				default:
					handled = false;
			}
			if (handled) {
				event.preventDefault();
				showControls();
			}
		};
	});

	useEffect(() => {
		const onKeyDown = (event: KeyboardEvent) => shortcutsRef.current(event);
		// A focused button would also click on the Space key release.
		const onKeyUp = (event: KeyboardEvent) => {
			if (
				event.key === " " &&
				event.target instanceof HTMLButtonElement &&
				event.target.getAttribute("aria-haspopup") !== "listbox"
			)
				event.preventDefault();
		};
		document.addEventListener("keydown", onKeyDown);
		document.addEventListener("keyup", onKeyUp);
		return () => {
			document.removeEventListener("keydown", onKeyDown);
			document.removeEventListener("keyup", onKeyUp);
		};
	}, []);

	const shownSubtitle =
		shownSubtitleIndex === null
			? null
			: (subtitleTracks.find(
					(track) => track.index === shownSubtitleIndex,
				) ?? null);

	// The More and Watch elsewhere menus open above their buttons.
	const moreButtonRef = useRef<HTMLButtonElement>(null);
	const elsewhereButtonRef = useRef<HTMLButtonElement>(null);
	const [menuAnchorRight, setMenuAnchorRight] = useState(16);
	const [moreView, setMoreView] = useState<MoreView>("main");
	const [playOnOpen, setPlayOnOpen] = useState(false);
	const openBarMenu = (
		target: "more" | "elsewhere",
		button: HTMLButtonElement | null,
		width: number,
	) => {
		if (panel === target) {
			setPanel(null);
			return;
		}
		const root = rootRef.current?.getBoundingClientRect();
		const bounds = button?.getBoundingClientRect();
		if (root && bounds) {
			const centre = bounds.left + bounds.width / 2;
			setMenuAnchorRight(
				clamp(
					root.right - centre - width / 2,
					16,
					Math.max(16, root.width - width - 16),
				),
			);
		}
		setPanel(target);
	};
	const openMoreMenu = (view: MoreView) => {
		setMoreView(view);
		openBarMenu("more", moreButtonRef.current, 264);
	};

	const VolumeIcon =
		muted || volume === 0 ? VolumeX : volume < 0.5 ? Volume1 : Volume2;
	const media = session?.media;
	const hasSubtitles = subtitleTracks.length > 0;

	// Taps on touch screens. Two quick taps on the left or right third seek back or forward,
	// and more taps on the same side keep adding. One tap shows or hides the controls, on the
	// sides once the second tap could no longer come.
	const tapSurface = (event: ReactPointerEvent<HTMLDivElement>) => {
		const bounds = event.currentTarget.getBoundingClientRect();
		const fraction =
			(event.clientX - bounds.left) / Math.max(1, bounds.width);
		const zone: TapZone =
			fraction < 1 / 3 ? "left" : fraction > 2 / 3 ? "right" : "middle";
		const now = Date.now();
		const last = tapRef.current;
		tapRef.current = { at: now, zone };
		if (tapTimerRef.current !== null) {
			window.clearTimeout(tapTimerRef.current);
			tapTimerRef.current = null;
		}
		const toggleControls = controlsVisible ? hideControls : showControls;
		if (zone === "middle") {
			toggleControls();
			return;
		}
		if (last && last.zone === zone && now - last.at < DOUBLE_TAP_MS) {
			skip(zone === "left" ? -SKIP_SECONDS : SKIP_SECONDS);
			return;
		}
		tapTimerRef.current = window.setTimeout(() => {
			tapTimerRef.current = null;
			toggleControls();
		}, DOUBLE_TAP_MS);
	};
	const cancelHoldTimer = () => {
		if (holdTimerRef.current === null) return;
		window.clearTimeout(holdTimerRef.current);
		holdTimerRef.current = null;
	};
	// A watch party shares one speed, so a hold there would speed up everyone. A paused
	// video has nothing to speed up, and a long press on it opens the menu as before.
	const startHold = (event: ReactPointerEvent<HTMLDivElement>) => {
		const video = videoRef.current;
		if (party || !video || video.paused) return;
		cancelHoldTimer();
		holdRef.current = {
			x: event.clientX,
			y: event.clientY,
			active: false,
			rate: playbackRate,
		};
		holdTimerRef.current = window.setTimeout(() => {
			holdTimerRef.current = null;
			holdRef.current.active = true;
			setPlaybackRate(HOLD_SPEED_RATE);
			setHoldSpeed(true);
		}, HOLD_SPEED_MS);
	};
	// Ends a hold or a touch still waiting to become one. True when a hold was running, in
	// which case lifting the finger is not a tap.
	const endHold = () => {
		cancelHoldTimer();
		if (!holdRef.current.active) return false;
		holdRef.current.active = false;
		setPlaybackRate(holdRef.current.rate);
		setHoldSpeed(false);
		return true;
	};
	const recentTouch = () =>
		Date.now() - lastTouchAtRef.current < TOUCH_MOUSE_MS;

	// Menus, notices and overlays stay mounted while they fade out.
	const settingsPresence = usePresence(panel === "settings");
	const bookmarksPresence = usePresence(panel === "bookmarks");
	const clipPresence = usePresence(panel === "clip");
	const subtitlesPresence = usePresence(panel === "subtitles");
	const infoPresence = usePresence(panel === "info");
	const morePresence = usePresence(panel === "more");
	const elsewherePresence = usePresence(panel === "elsewhere");
	const shortcutsPresence = usePresence(panel === "shortcuts");
	const skipMarker = useHeldValue(
		errorMessage ? null : episodeFlow.skipMarker,
		(marker) => `${marker.kind}:${marker.start}`,
	);
	const skipPresence = usePresence(
		episodeFlow.skipMarker !== null && !errorMessage,
	);
	const upNext = useHeldValue(
		errorMessage ? null : episodeFlow.upNext,
		(state) =>
			`${state.item.mediaType}:${state.item.mediaId}:${state.secondsLeft}`,
	);
	const upNextPresence = usePresence(
		episodeFlow.upNext !== null && !errorMessage,
	);
	const offsetText = useHeldValue(offsetNotice);
	const offsetPresence = usePresence(offsetNotice !== null);
	// The stall spinner stays hidden under a seek notice and while the seek bar is dragged.
	const busyPresence = usePresence(
		(loading || (stalled && !feedback.mounted && !scrubbing)) &&
			!errorMessage,
	);
	const errorText = useHeldValue(errorMessage);
	const errorPresence = usePresence(errorMessage !== null);
	const endedOpen =
		ended &&
		nextItem !== null &&
		!errorMessage &&
		!episodeFlow.upNext &&
		!episodeFlow.stillWatching;
	const endedItem = useHeldValue(
		endedOpen ? nextItem : null,
		(item) => `${item.mediaType}:${item.mediaId}`,
	);
	const endedPresence = usePresence(endedOpen);

	// Menus open just above the seek bar, which sits higher once the controls wrap.
	const menuBottom = Math.max(96, bottomBarHeight - 52);

	// Brightness, contrast, saturation and the picture's shape.
	const videoFilter = pictureFilter(pictureSettings);
	const videoShape = aspectStyle(
		pictureSettings.aspect,
		playerSize.width,
		playerSize.height,
	);

	return (
		<div
			ref={rootRef}
			className="relative w-full h-full overflow-hidden"
			onContextMenu={(event) => {
				// Text fields keep the browser's own menu for paste.
				if (isTypingTarget(event.target)) return;
				event.preventDefault();
				// A long press that is a hold for speed opens no menu.
				if (holdTimerRef.current !== null || holdRef.current.active)
					return;
				openContextMenu(event);
			}}
			style={{
				[MENU_BOTTOM_PROPERTY]: `${menuBottom}px`,
				background: ambient ?? "#000",
				userSelect: "none",
				cursor: controlsShown ? undefined : "none",
			}}
			onMouseMove={() => {
				if (!recentTouch()) showControls();
			}}
			onPointerDown={(event) => {
				if (event.pointerType === "touch") {
					lastTouchAtRef.current = Date.now();
					// Taps on the picture show or hide the controls themselves.
					if (event.target === surfaceRef.current) return;
				}
				showControls();
			}}
		>
			<style>{PLAYER_FADE_CSS}</style>
			<video
				ref={videoRef}
				className="absolute inset-0 w-full h-full object-contain"
				style={{
					objectFit: videoShape.objectFit,
					filter: videoFilter,
					transform: videoShape.transform,
					...(videoShape.box ?? {}),
				}}
				poster={media?.backdropUrl ?? undefined}
				autoPlay
				playsInline
				preload="auto"
				aria-label={media?.title ?? "Video"}
				{...{ [CUE_TARGET_ATTRIBUTE]: "" }}
			>
				{/* The map's value is not named track, since the compiler renames a variable of the
				    same name as the element and the build then writes an unknown tag. */}
				{subtitleTracks
					.filter((entry) => vttUrlOf(entry))
					.map((entry) => (
						<track
							key={`${session?.playSessionId}-${entry.index}-${vttUrlOf(entry)}`}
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
			<SecondSubtitle
				videoRef={videoRef}
				trackId={secondTrackId}
				offsetMs={secondTrack?.offsetMs ?? 0}
				sessionKey={
					session
						? `${session.playSessionId}|${secondTrack ? vttUrlOf(secondTrack) : ""}`
						: null
				}
				topInset={controlsShown ? SECOND_SUBTITLE_TOP_INSET : 0}
			/>
			{listening && media && (
				<div
					className="absolute inset-0 flex flex-col items-center justify-center gap-4 p-6 text-center pointer-events-none"
					data-testid="listen-mode"
					style={{ backgroundColor: "#000" }}
				>
					{(media.posterUrl ?? media.backdropUrl) && (
						// eslint-disable-next-line @next/next/no-img-element -- remote artwork
						<img
							src={
								media.posterUrl ??
								media.backdropUrl ??
								undefined
							}
							alt=""
							className="rounded-xl shadow-2xl object-contain"
							style={{ maxHeight: "45%", maxWidth: "70%" }}
						/>
					)}
					<p className="flex items-center gap-2 text-sm text-white/80">
						<Headphones className="w-4 h-4" />
						Listen mode plays the sound only, so the screen can stay
						off
					</p>
				</div>
			)}

			{/* Click target over the picture. A click toggles playback and a double click
			    toggles full screen. Touch screens tap and double tap instead, see tapSurface. */}
			<div
				ref={surfaceRef}
				className="absolute inset-0"
				data-testid="player-surface"
				style={{
					touchAction: "none",
					cursor:
						subtitleDrag.over || subtitleDrag.dragPlace !== null
							? "move"
							: undefined,
				}}
				onPointerDown={(event) => {
					subtitleDrag.begin(event);
					if (event.pointerType === "touch") startHold(event);
				}}
				onPointerMove={(event) => {
					if (subtitleDrag.move(event)) {
						cancelHoldTimer();
						return;
					}
					if (holdTimerRef.current === null) return;
					const moved = Math.hypot(
						event.clientX - holdRef.current.x,
						event.clientY - holdRef.current.y,
					);
					if (moved > HOLD_MOVE_PX) cancelHoldTimer();
				}}
				onPointerCancel={(event) => {
					subtitleDrag.end(event);
					endHold();
				}}
				onPointerUp={(event) => {
					if (subtitleDrag.end(event)) {
						endHold();
						return;
					}
					if (event.pointerType !== "touch") return;
					if (!endHold()) tapSurface(event);
				}}
				onClick={() => {
					if (subtitleDrag.swallowsClick() || recentTouch()) return;
					togglePlay();
				}}
				onDoubleClick={() => {
					if (subtitleDrag.swallowsClick() || recentTouch()) return;
					toggleFullscreen();
				}}
			/>

			{subtitleDrag.dragPlace !== null && (
				<div
					className="absolute left-0 right-0 pointer-events-none border-t-2 border-dashed border-white/50"
					style={{
						bottom: `${subtitleDrag.dragPlace.positionPercent}%`,
					}}
					role="status"
					data-testid="subtitle-drag-guide"
				>
					<span
						className="absolute mt-1 px-3 py-1.5 rounded-full bg-black/70 text-white text-sm font-medium whitespace-nowrap"
						style={{
							left: `${subtitleDrag.dragPlace.horizontalPercent ?? SUBTITLE_CENTER_PERCENT}%`,
							transform: "translateX(-50%)",
						}}
					>
						{subtitleDrag.dragPlace.horizontalPercent === null
							? "Centered"
							: `${subtitleDrag.dragPlace.horizontalPercent}% across`}
						, {subtitleDrag.dragPlace.positionPercent}% up
					</span>
				</div>
			)}
			{holdSpeed && (
				<div
					className="absolute left-0 right-0 flex justify-center pointer-events-none"
					style={{ top: "calc(1rem + var(--safe-top))" }}
					role="status"
					data-testid="hold-speed"
				>
					<span className="inline-flex items-center gap-2 px-3 py-1.5 rounded-full bg-black/70 text-white text-sm font-medium">
						<FastForward className="w-4 h-4" />
						{speedLabel(HOLD_SPEED_RATE)}
					</span>
				</div>
			)}
			{reconnecting && !errorMessage && (
				<div
					className="absolute left-0 right-0 flex justify-center pointer-events-none"
					style={{ top: 96 }}
					role="status"
				>
					<span className="flex items-center gap-2 px-3 py-1.5 rounded-lg bg-black/60 text-white text-sm font-medium">
						<Loader2 className="w-4 h-4 animate-spin" />
						{RECONNECTING_MESSAGE}
					</span>
				</div>
			)}
			{offsetPresence.mounted && offsetText && (
				<div
					className="absolute left-0 right-0 flex justify-center pointer-events-none"
					style={{ top: 96 }}
					aria-live="polite"
				>
					<span
						className={`${FADE_CLASS} px-3 py-1.5 rounded-lg bg-black/60 text-white text-sm font-medium`}
						style={fadeStyle(offsetPresence.visible, 0, -8)}
					>
						{offsetText}
					</span>
				</div>
			)}

			{busyPresence.mounted && (
				<div
					className={`${FADE_CLASS} absolute inset-0 flex flex-col items-center justify-center gap-4 pointer-events-none`}
					style={fadeStyle(busyPresence.visible)}
				>
					<Loader2 className="w-12 h-12 text-white animate-spin" />
					{loading && (
						<p className="text-sm text-white/80">
							Starting playback
						</p>
					)}
				</div>
			)}

			{sleepNotice && !playing && !errorMessage && (
				<div
					className="absolute left-0 right-0 flex justify-center pointer-events-none"
					style={{ top: 96 }}
					aria-live="polite"
				>
					<span className="flex items-center gap-2 px-3 py-1.5 rounded-lg bg-black/60 text-white text-sm font-medium">
						<Moon className="w-4 h-4" />
						The sleep timer paused playback
					</span>
				</div>
			)}

			{feedback.mounted && feedback.feedback && (
				<ActionFeedbackOverlay
					feedback={feedback.feedback}
					visible={feedback.visible}
				/>
			)}

			{errorPresence.mounted && errorText && (
				<div
					role={errorMessage ? "alert" : undefined}
					className={`${FADE_CLASS} absolute inset-0 flex items-center justify-center p-6 bg-black/80`}
					style={fadeStyle(errorPresence.visible)}
					aria-hidden={errorMessage ? undefined : true}
				>
					<div className="max-w-md w-full bg-card text-card-foreground border border-border rounded-xl shadow-2xl p-6 text-center space-y-4">
						<AlertCircle className="w-10 h-10 text-destructive mx-auto" />
						<p className="text-sm">{errorText}</p>
						<div className="flex items-center justify-center gap-2">
							<button
								onClick={retry}
								className="flex items-center gap-2 px-4 py-2 bg-primary text-primary-foreground rounded-lg hover:opacity-90 transition font-medium cursor-pointer"
							>
								<RefreshCw className="w-4 h-4" />
								Try again
							</button>
							<button
								onClick={onExit}
								className="flex items-center gap-2 px-4 py-2 bg-muted rounded-lg hover:bg-muted/80 transition font-medium cursor-pointer"
							>
								<ArrowLeft className="w-4 h-4" />
								Go back
							</button>
						</div>
					</div>
				</div>
			)}

			{(skipPresence.mounted || upNextPresence.mounted) && (
				<div
					className="absolute right-4 flex flex-col items-end gap-3"
					style={{
						bottom: controlsShown
							? Math.max(128, bottomBarHeight - 24)
							: 32,
						transition: "bottom 300ms ease-out",
					}}
				>
					{skipPresence.mounted && skipMarker && (
						<div
							className={FADE_CLASS}
							style={fadeStyle(skipPresence.visible, 16, 0)}
							aria-hidden={
								episodeFlow.skipMarker ? undefined : true
							}
						>
							<SkipButton
								key={`${skipMarker.kind}-${skipMarker.start}`}
								marker={skipMarker}
								onSkip={episodeFlow.skip}
							/>
						</div>
					)}
					{upNextPresence.mounted && upNext && (
						<div
							className={FADE_CLASS}
							style={fadeStyle(upNextPresence.visible, 0, 16)}
							aria-hidden={episodeFlow.upNext ? undefined : true}
						>
							<UpNextCard
								item={upNext.item}
								imageUrl={upNextImage}
								secondsLeft={upNext.secondsLeft}
								onPlayNow={episodeFlow.playNext}
								onCancel={episodeFlow.cancelNext}
								open={episodeFlow.upNext !== null}
							/>
						</div>
					)}
				</div>
			)}

			{episodeFlow.stillWatching && !errorMessage && (
				<StillWatchingPrompt
					item={nextItem}
					onKeepWatching={episodeFlow.keepWatching}
					onStop={onExit}
					onDismiss={episodeFlow.dismissStillWatching}
				/>
			)}

			{endedPresence.mounted && endedItem && (
				<div
					className={`${FADE_CLASS} absolute inset-0 flex items-center justify-center p-6 bg-black/60`}
					style={fadeStyle(endedPresence.visible)}
					aria-hidden={endedOpen ? undefined : true}
				>
					<div
						className={`${FADE_CLASS} max-w-md w-full bg-card text-card-foreground border border-border rounded-xl shadow-2xl p-6 space-y-4`}
						style={fadeStyle(endedPresence.visible, 0, 16)}
					>
						<p className="text-xs uppercase tracking-wider text-muted-foreground">
							Up next
						</p>
						<p className="text-lg font-semibold">
							{endedItem.title}
						</p>
						<div className="flex items-center gap-2">
							<button
								onClick={() => onNext(endedItem)}
								className="flex items-center gap-2 px-4 py-2 bg-primary text-primary-foreground rounded-lg hover:opacity-90 transition font-medium cursor-pointer"
							>
								<SkipForward className="w-4 h-4" />
								Play next episode
							</button>
							<button
								onClick={onExit}
								className="px-4 py-2 bg-muted rounded-lg hover:bg-muted/80 transition font-medium cursor-pointer"
							>
								Back
							</button>
						</div>
					</div>
				</div>
			)}

			{statsOpen && session && (
				<StatsOverlay
					session={session}
					videoRef={videoRef}
					statsSourceRef={statsSourceRef}
					adaptive={adaptive}
					subtitle={shownSubtitle}
					subtitleDrawing={
						subtitles.renderMode
							? SUBTITLE_DRAWING_LABELS[subtitles.renderMode]
							: shownSubtitle
								? SUBTITLE_DRAWING_LABELS.burn
								: null
					}
					playbackRate={playbackRate}
					top={controlsShown ? 88 : 16}
					onClose={toggleStats}
				/>
			)}

			{/* Top bar */}
			<div
				className={`${FADE_CLASS} absolute top-0 left-0 right-0 px-4 pt-4 flex items-start gap-3`}
				style={{
					...fadeStyle(controlsShown, 0, -12, CONTROLS_FADE_MS),
					paddingTop: "calc(1rem + var(--safe-top))",
					paddingLeft: "calc(1rem + var(--safe-left))",
					paddingRight: "calc(1rem + var(--safe-right))",
					right: partyPanelInset,
					paddingBottom: 48,
					backgroundImage:
						"linear-gradient(to bottom, rgba(0, 0, 0, 0.8), transparent)",
				}}
			>
				<button
					onClick={onExit}
					className={CONTROL_BUTTON_CLASS}
					aria-label="Back"
					title="Back"
				>
					<ArrowLeft className="w-6 h-6" />
				</button>
				<div className="flex-1 min-w-0" style={{ paddingTop: 4 }}>
					<h1 className="text-xl font-semibold text-white truncate">
						{media?.title ?? ""}
					</h1>
					{media?.subtitle && (
						<p className="text-sm text-white/80 truncate">
							{media.subtitle}
						</p>
					)}
				</div>
				{nextItem && (
					<button
						onClick={() => nextItem && onNext(nextItem)}
						className="flex items-center gap-2 px-3 py-2 rounded-lg bg-white/10 text-white hover:bg-white/20 transition text-sm font-medium cursor-pointer"
						title={nextItem.title}
					>
						<SkipForward className="w-4 h-4" />
						Next episode
					</button>
				)}
			</div>

			{/* Bottom controls */}
			<div
				ref={bottomBarRef}
				className={`${FADE_CLASS} absolute bottom-0 left-0 right-0 bg-gradient-to-t from-black/90 via-black/40 to-transparent px-4 pb-4`}
				style={{
					...fadeStyle(controlsShown, 0, 12, CONTROLS_FADE_MS),
					paddingBottom: "calc(1rem + var(--safe-bottom))",
					paddingLeft: "calc(1rem + var(--safe-left))",
					paddingRight: "calc(1rem + var(--safe-right))",
					right: partyPanelInset,
					paddingTop: 64,
				}}
			>
				<SeekBar
					currentTime={currentTime}
					duration={duration}
					bufferedEnd={bufferedEnd}
					chapters={session?.chapters}
					thumbnails={session?.thumbnails}
					onSeek={seekTo}
					onScrubChange={setScrubbing}
					hidePreviewsAfter={
						session?.spoilerFree ? currentTime : null
					}
				/>
				<div className="flex flex-wrap items-center gap-1 mt-1">
					<button
						onClick={togglePlay}
						className={CONTROL_BUTTON_CLASS}
						aria-label={playing ? "Pause" : "Play"}
						title={playing ? "Pause (k)" : "Play (k)"}
					>
						<PlayPauseIcon playing={playing} />
					</button>
					<button
						onClick={() => skip(-SKIP_SECONDS)}
						className={CONTROL_BUTTON_CLASS}
						aria-label={`Back ${SKIP_SECONDS} seconds`}
						title={`Back ${SKIP_SECONDS} seconds`}
					>
						<SkipSecondsIcon
							seconds={SKIP_SECONDS}
							forward={false}
						/>
					</button>
					<button
						onClick={() => skip(SKIP_SECONDS)}
						className={CONTROL_BUTTON_CLASS}
						aria-label={`Forward ${SKIP_SECONDS} seconds`}
						title={`Forward ${SKIP_SECONDS} seconds`}
					>
						<SkipSecondsIcon seconds={SKIP_SECONDS} forward />
					</button>
					<div className="flex items-center gap-1 group">
						<button
							onClick={toggleMute}
							className={CONTROL_BUTTON_CLASS}
							aria-label={muted ? "Unmute" : "Mute"}
							title={muted ? "Unmute (m)" : "Mute (m)"}
						>
							<VolumeIcon className="w-5 h-5" />
						</button>
						<VolumeSlider
							level={muted ? 0 : volume}
							onChange={setVolume}
						/>
					</div>
					<span className="ml-2 text-sm text-white font-mono whitespace-nowrap">
						{formatTimecode(currentTime)}
						<span className="text-white/80">
							{" / "}
							{formatTimecode(duration)}
						</span>
					</span>
					{sleep.timer && (
						<span
							className="ml-2 inline-flex items-center gap-1 text-sm text-white/80 whitespace-nowrap"
							title="Sleep timer"
						>
							<Moon className="w-4 h-4" />
							{sleepLabel(sleep.state.secondsLeft) ??
								"Ends with this one"}
						</span>
					)}
					{/* Wraps onto a second line on narrow screens, kept to the right. */}
					<div className="flex flex-wrap items-center justify-end gap-1 ml-auto">
						<button
							onClick={() =>
								setPanel(
									panel === "subtitles" ? null : "subtitles",
								)
							}
							className={`${CONTROL_BUTTON_CLASS} relative ${subtitlesOn ? "text-primary" : ""}`}
							aria-label={
								subtitlesOn
									? "Audio and subtitles, subtitles on"
									: "Audio and subtitles, subtitles off"
							}
							aria-haspopup="dialog"
							aria-expanded={panel === "subtitles"}
							title={
								subtitlesOn
									? "Audio and subtitles. Subtitles are on, c turns them off"
									: hasSubtitles
										? "Audio and subtitles. Subtitles are off, c turns them on"
										: "Audio and subtitles"
							}
							disabled={!session}
							data-state={subtitlesOn ? "on" : "off"}
						>
							{subtitlesOn ? (
								<Captions className="w-5 h-5" />
							) : (
								<CaptionsOff className="w-5 h-5" />
							)}
							{subtitlesOn && (
								<span
									className="absolute left-2 right-2 rounded-full bg-primary"
									style={{ bottom: 2, height: 2 }}
									aria-hidden="true"
								/>
							)}
						</button>
						<button
							onClick={() =>
								setPanel(
									panel === "settings" ? null : "settings",
								)
							}
							className={CONTROL_BUTTON_CLASS}
							aria-label="Playback settings"
							title="Playback settings"
							disabled={!session}
						>
							<Settings className="w-5 h-5" />
						</button>
						<button
							ref={elsewhereButtonRef}
							onClick={() =>
								openBarMenu(
									"elsewhere",
									elsewhereButtonRef.current,
									280,
								)
							}
							className={`${CONTROL_BUTTON_CLASS} ${activeCast ? "text-primary" : ""}`}
							aria-label="Watch elsewhere"
							aria-haspopup="menu"
							aria-expanded={panel === "elsewhere"}
							title="Watch elsewhere, on another device or in picture in picture"
						>
							<MonitorUp className="w-5 h-5" />
						</button>
						<PlayOnButton
							className={CONTROL_BUTTON_CLASS}
							menuStyle={{ bottom: menuBottom, right: 16 }}
							open={playOnOpen}
							onOpenChange={setPlayOnOpen}
							item={
								session
									? {
											mediaType: session.media.mediaType,
											mediaId: session.media.mediaId,
											getPosition: () =>
												videoRef.current?.currentTime ??
												0,
											audioIndex:
												session.selectedAudioIndex,
											subtitleIndex:
												textSubtitleIndex ??
												session.selectedSubtitleIndex,
										}
									: null
							}
							videoRef={videoRef}
							onHandoff={pauseVideo}
						/>
						<button
							ref={moreButtonRef}
							onClick={() => openMoreMenu("main")}
							className={`${CONTROL_BUTTON_CLASS} ${listening || playbackRate !== 1 ? "text-primary" : ""}`}
							aria-label="More"
							aria-haspopup="menu"
							aria-expanded={panel === "more"}
							title={
								playbackRate !== 1
									? `More, playing at ${playbackRate}x`
									: "More"
							}
						>
							<Ellipsis className="w-5 h-5" />
						</button>
						<button
							onClick={toggleFullscreen}
							className={CONTROL_BUTTON_CLASS}
							aria-label={
								isFullscreen
									? "Exit full screen"
									: "Full screen"
							}
							title={
								isFullscreen
									? "Exit full screen (f)"
									: "Full screen (f)"
							}
						>
							{isFullscreen ? (
								<Minimize className="w-5 h-5" />
							) : (
								<Maximize className="w-5 h-5" />
							)}
						</button>
					</div>
				</div>
			</div>

			{/* After the top and bottom bars, so the party buttons and panel sit above them.
			    Watch parties play library items, so an extra offers none. */}
			{mediaType !== "extra" && (
				<PartyExtras
					room={party}
					videoRef={videoRef}
					mediaType={mediaType}
					mediaId={mediaId}
					title={media?.title ?? ""}
					controlsShown={controlsShown}
					onPartyStarted={onPartyStarted}
					partyQuality={partyQualityOfHeight(chosenHeight)}
					onPanelInset={setPartyPanelInset}
					bottomOffset={
						controlsShown ? Math.max(128, bottomBarHeight) : 32
					}
				/>
			)}

			{settingsPresence.mounted && session && (
				<FadeLayer
					open={panel === "settings"}
					visible={settingsPresence.visible}
				>
					<PlayerSettingsPanel
						session={session}
						request={request}
						open={panel === "settings"}
						onClose={() => setPanel(null)}
						onQualityChange={(maxHeight) => {
							partyQuality.noteChoice(maxHeight);
							changeStream({ maxHeight: maxHeight ?? undefined });
						}}
						adaptive={adaptive}
						qualityCap={partyQuality.capHeight}
						onLevelChange={(index) => {
							partyQuality.noteChoice(
								index < 0
									? (request.maxHeight ?? null)
									: (adaptive?.levels.find(
											(level) => level.index === index,
										)?.height ?? null),
							);
							levelControlRef.current?.setLevel(index);
							setAdaptiveState((previous) =>
								previous
									? {
											...previous,
											pinnedLevel:
												index < 0 ? null : index,
										}
									: previous,
							);
						}}
						onHdrModeChange={(hdrMode) =>
							changeStream({ hdrMode: hdrMode ?? undefined })
						}
						onVersionChange={(versionFileId) =>
							changeStream({
								fileId: versionFileId,
								rememberVersion: true,
							})
						}
						showAutoplay={showAutoplay}
						onShowAutoplayChange={changeShowAutoplay}
						sleepTimer={sleep.timer}
						onSleepMinutes={sleep.chooseMinutes}
						onSleepAtEnd={sleep.chooseItemEnd}
						sleepItemLabel={
							mediaType === "movie"
								? "At the end of this movie"
								: "At the end of this episode"
						}
					/>
				</FadeLayer>
			)}
			{bookmarksPresence.mounted && extrasType && session && (
				<FadeLayer
					open={panel === "bookmarks"}
					visible={bookmarksPresence.visible}
				>
					<BookmarksPanel
						mediaType={extrasType}
						mediaId={session.media.mediaId}
						position={panelPosition}
						onJump={seekTo}
						onClose={() => setPanel(null)}
						open={panel === "bookmarks"}
					/>
				</FadeLayer>
			)}
			{clipPresence.mounted && extrasType && session && (
				<FadeLayer
					open={panel === "clip"}
					visible={clipPresence.visible}
				>
					<ClipPanel
						mediaType={extrasType}
						mediaId={session.media.mediaId}
						fileId={playingFileId}
						position={panelPosition}
						duration={duration}
						onClose={() => setPanel(null)}
						open={panel === "clip"}
					/>
				</FadeLayer>
			)}
			{subtitlesPresence.mounted && session && (
				<FadeLayer
					open={panel === "subtitles"}
					visible={subtitlesPresence.visible}
				>
					<SubtitleMenu
						mediaType={mediaType}
						mediaId={mediaId}
						playSessionId={session.playSessionId}
						tracks={subtitleTracks}
						selectedIndex={shownSubtitleIndex}
						onSelect={selectSubtitle}
						onClose={() => setPanel(null)}
						open={panel === "subtitles"}
						onTrackAdded={subtitles.addTrack}
						preferredLanguage={
							subtitles.activeTrack?.language ??
							subtitleTracks.find((track) => track.default)
								?.language ??
							null
						}
						syncJob={subtitles.syncJob}
						syncError={subtitles.syncError}
						onSync={(index) => void subtitles.startSync(index)}
						offsetMs={subtitles.offsetMs}
						onOffsetChange={(offsetMs) => {
							if (textSubtitleIndex !== null)
								subtitles.setOffset(
									textSubtitleIndex,
									offsetMs,
								);
						}}
						offsetError={subtitles.offsetError}
						style={subtitles.style}
						onStyleChange={(style) =>
							void subtitles.saveStyle(style)
						}
						styleSaving={subtitles.styleSaving}
						styleError={subtitles.styleError}
						rendererError={subtitles.rendererError}
						secondSubtitleIndex={secondTrack?.index ?? null}
						onSecondSubtitleChange={setSecondSubtitleIndex}
						audioTracks={session.audioTracks}
						selectedAudioIndex={session.selectedAudioIndex}
						onAudioChange={(index) => {
							rememberAudio(index);
							changeStream({ audioStreamIndex: index });
						}}
					/>
				</FadeLayer>
			)}
			{infoPresence.mounted && session && (
				<FadeLayer
					open={panel === "info"}
					visible={infoPresence.visible}
				>
					<StreamInfoPanel
						session={session}
						maxHeight={request.maxHeight}
						adaptive={adaptive}
						subtitleDrawing={
							subtitles.renderMode
								? SUBTITLE_DRAWING_LABELS[subtitles.renderMode]
								: null
						}
						onClose={() => setPanel(null)}
						open={panel === "info"}
					/>
				</FadeLayer>
			)}
			{morePresence.mounted && (
				<FadeLayer
					open={panel === "more"}
					visible={morePresence.visible}
				>
					<MoreMenu
						key={moreView}
						initialView={moreView}
						onClose={() => setPanel(null)}
						open={panel === "more"}
						anchorRight={menuAnchorRight}
						actions={{
							listening,
							onToggleListen: extrasType ? toggleListen : null,
							onBookmark: extrasType
								? () => togglePanelAt("bookmarks")
								: null,
							onClip:
								extrasType && canClip && !listening
									? () => togglePanelAt("clip")
									: null,
							rate: playbackRate,
							onRate: changeSpeed,
							onStreamInfo: session
								? () => setPanel("info")
								: null,
							statsOpen: statsOpen && session !== null,
							onToggleStats: session ? toggleStats : null,
							player: session
								? {
										settings: playerSettings,
										titleWord:
											mediaType === "movie"
												? "movie"
												: "show",
										loudnessKnown: session.loudness != null,
										chapters: session.chapters ?? [],
										position: currentTime,
										onSeek: seekTo,
										onScreenshot: screenshotOffered
											? () => void captureScreenshot()
											: null,
										screenshotBusy,
									}
								: null,
						}}
					/>
				</FadeLayer>
			)}
			{elsewherePresence.mounted && (
				<FadeLayer
					open={panel === "elsewhere"}
					visible={elsewherePresence.visible}
				>
					<WatchElsewhereMenu
						onClose={() => setPanel(null)}
						open={panel === "elsewhere"}
						anchorRight={menuAnchorRight}
						onPlayOn={() => setPlayOnOpen(true)}
						casting={activeCast?.name ?? null}
						onPictureInPicture={
							pipAvailable ? togglePictureInPicture : null
						}
						inPictureInPicture={inPictureInPicture}
					/>
				</FadeLayer>
			)}
			{shortcutsPresence.mounted && (
				<FadeLayer
					open={panel === "shortcuts"}
					visible={shortcutsPresence.visible}
				>
					<ShortcutsPanel
						onClose={() => setPanel(null)}
						open={panel === "shortcuts"}
					/>
				</FadeLayer>
			)}
			{panel === "context" && (
				<PlayerContextMenu
					x={contextAt.x}
					y={contextAt.y}
					onClose={() => setPanel(null)}
					actions={{
						statsOpen: statsOpen && session !== null,
						onToggleStats: toggleStats,
						loop,
						onToggleLoop: () => setLoop((value) => !value),
						onCopyLink: () => copyItemLink(false),
						onCopyLinkAtTime: () => copyItemLink(true),
						onPictureInPicture: pipAvailable
							? togglePictureInPicture
							: null,
						rate: playbackRate,
						onRate: changeSpeed,
						onShortcuts: () => setPanel("shortcuts"),
						onStreamInfo: () => setPanel("info"),
						fullscreen: isFullscreen,
						onToggleFullscreen: toggleFullscreen,
						onBookmarks: extrasType
							? () => togglePanelAt("bookmarks")
							: null,
					}}
				/>
			)}
			{cinema.state === "playing" && (
				<CinemaPreroll
					trailers={cinema.trailers}
					onDone={finishCinema}
				/>
			)}
		</div>
	);
}
