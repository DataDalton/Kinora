// Loads the Google Cast Web Sender SDK from Google's own address the first time casting is
// offered, and describes the parts of it Kinora uses. The SDK only works in Chrome and
// browsers built on it. Elsewhere it reports that casting is unavailable.

export const CAST_SDK_URL =
	"https://www.gstatic.com/cv/js/sender/v1/cast_sender.js?loadCastFramework=1";
// The SDK is treated as unavailable when it has not answered within this time.
const SDK_TIMEOUT_MS = 10000;

export interface CastRemotePlayer {
	isConnected: boolean;
	isMediaLoaded: boolean;
	isPaused: boolean;
	currentTime: number;
	duration: number;
	volumeLevel: number;
	isMuted: boolean;
	playerState: string | null;
}

export interface CastRemotePlayerController {
	playOrPause: () => void;
	stop: () => void;
	seek: () => void;
	setVolumeLevel: () => void;
	muteOrUnmute: () => void;
	addEventListener: (type: string, handler: (event: unknown) => void) => void;
	removeEventListener: (
		type: string,
		handler: (event: unknown) => void,
	) => void;
}

export interface CastMediaSession {
	idleReason?: string | null;
	editTracksInfo: (
		request: unknown,
		onSuccess: () => void,
		onError: (error: unknown) => void,
	) => void;
}

// What the SDK reports about the receiver of a session. capabilities holds values of
// chrome.cast.Capability such as "video_out". modelName is read when the SDK supplies it.
export interface CastReceiver {
	friendlyName?: string;
	capabilities?: string[];
	modelName?: string;
}

export interface CastSession {
	loadMedia: (request: unknown) => Promise<unknown>;
	getMediaSession: () => CastMediaSession | null;
	getCastDevice: () => CastReceiver | null;
}

export interface CastContext {
	setOptions: (options: Record<string, unknown>) => void;
	requestSession: () => Promise<unknown>;
	getCurrentSession: () => CastSession | null;
	endCurrentSession: (stopCasting: boolean) => void;
	addEventListener: (
		type: string,
		handler: (event: { sessionState?: string }) => void,
	) => void;
	removeEventListener: (
		type: string,
		handler: (event: { sessionState?: string }) => void,
	) => void;
}

export interface CastFramework {
	CastContext: { getInstance: () => CastContext };
	CastContextEventType: { SESSION_STATE_CHANGED: string };
	SessionState: { SESSION_ENDED: string };
	RemotePlayer: new () => CastRemotePlayer;
	RemotePlayerController: new (
		player: CastRemotePlayer,
	) => CastRemotePlayerController;
	RemotePlayerEventType: { ANY_CHANGE: string };
}

type Constructor<T = Record<string, unknown>> = new (...args: never[]) => T;

export interface ChromeCast {
	AutoJoinPolicy: { ORIGIN_SCOPED: string };
	Image: new (url: string) => unknown;
	media: {
		DEFAULT_MEDIA_RECEIVER_APP_ID: string;
		MediaInfo: new (
			contentId: string,
			contentType: string,
		) => Record<string, unknown>;
		GenericMediaMetadata: Constructor;
		LoadRequest: new (mediaInfo: unknown) => Record<string, unknown>;
		Track: new (trackId: number, type: string) => Record<string, unknown>;
		TrackType: { TEXT: string };
		TextTrackType: { SUBTITLES: string };
		StreamType: { BUFFERED: string };
		HlsSegmentFormat?: { FMP4: string };
		HlsVideoSegmentFormat?: { FMP4: string };
		EditTracksInfoRequest: new (activeTrackIds: number[]) => unknown;
	};
}

interface CastWindow {
	cast?: { framework?: CastFramework };
	chrome?: { cast?: ChromeCast };
	__onGCastApiAvailable?: (available: boolean) => void;
}

function castWindow(): CastWindow {
	return window as unknown as CastWindow;
}

export function castFramework(): CastFramework | null {
	if (typeof window === "undefined") return null;
	return castWindow().cast?.framework ?? null;
}

export function chromeCast(): ChromeCast | null {
	if (typeof window === "undefined") return null;
	return castWindow().chrome?.cast ?? null;
}

let initialized = false;

// Points the SDK at the Default Media Receiver, which needs no registered app id.
function initialize(): boolean {
	const framework = castFramework();
	const chrome = chromeCast();
	if (!framework || !chrome) return false;
	if (!initialized) {
		framework.CastContext.getInstance().setOptions({
			receiverApplicationId: chrome.media.DEFAULT_MEDIA_RECEIVER_APP_ID,
			autoJoinPolicy: chrome.AutoJoinPolicy.ORIGIN_SCOPED,
		});
		initialized = true;
	}
	return true;
}

let loading: Promise<boolean> | null = null;

// Resolves true when casting is available in this browser.
export function loadCastSdk(): Promise<boolean> {
	if (typeof window === "undefined") return Promise.resolve(false);
	if (castFramework() && chromeCast()) return Promise.resolve(initialize());
	loading ??= new Promise<boolean>((resolve) => {
		let settled = false;
		const settle = (available: boolean) => {
			if (settled) return;
			settled = true;
			window.clearTimeout(timer);
			resolve(available && initialize());
		};
		// A script that failed to arrive is tried again the next time casting is offered.
		const failed = () => {
			settle(false);
			loading = null;
			script.remove();
		};
		const timer = window.setTimeout(failed, SDK_TIMEOUT_MS);
		castWindow().__onGCastApiAvailable = (available) => settle(available);
		const script = document.createElement("script");
		script.src = CAST_SDK_URL;
		script.async = true;
		script.onerror = failed;
		document.head.appendChild(script);
	});
	return loading;
}

// Forgets a finished load, for tests.
export function resetCastSdk(): void {
	loading = null;
	initialized = false;
}
