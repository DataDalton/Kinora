// Casting to a Chromecast with the Default Media Receiver. Each cast opens its own playback
// session with the capabilities of a Chromecast, so the server picks direct play or conversion
// for the TV and not for this browser. The receiver fetches the stream itself, so the stream
// address must be one the TV can reach with a certificate it trusts.

import {
	createPlaybackSession,
	reportProgress,
	stopPlaybackSession,
	type SessionMediaType,
	type PlaybackSession,
} from "@/lib/api/playback";
import type { DeviceCapabilities } from "@/lib/playback/capabilities";
import { audioTrackLabel, subtitleTrackLabel } from "@/lib/playback/labels";
import { PROGRESS_INTERVAL_MS } from "@/lib/playback/sessionReporter";
import {
	castFramework,
	chromeCast,
	loadCastSdk,
	type CastContext,
	type CastReceiver,
	type CastRemotePlayer,
	type CastRemotePlayerController,
	type CastSession,
} from "./castSdk";
import { SnapshotStore, type RemoteController } from "./controllers";
import { IDLE_STATE, type RemoteCommand, type RemoteState } from "./types";

// What the Default Media Receiver decodes on every Chromecast. Surround audio passes through
// to the TV or receiver unchanged. HEVC is added only for receivers known to decode it.
export const CHROMECAST_CAPABILITIES: DeviceCapabilities = {
	videoCodecs: ["h264"],
	audioCodecs: ["aac", "mp3", "ac3", "eac3"],
	containers: ["mp4"],
	nativeHls: true,
	mse: true,
	hdr: { hdr10: false, hlg: false, dolbyVision: false },
	maxHeight: 1080,
	maxAudioChannels: 6,
};

export const CHROMECAST_HEVC_CAPABILITIES: DeviceCapabilities = {
	...CHROMECAST_CAPABILITIES,
	videoCodecs: ["h264", "hevc"],
};

// Receiver names of models that decode HEVC. Chromecast Ultra, Chromecast with Google TV and
// the Google TV Streamer, plus Android TV and Google TV sets with the Cast receiver built in.
// Older Chromecasts and audio only receivers decode H.264 alone.
const HEVC_MODEL_PATTERNS = [
	/chromecast\s*ultra/i,
	/google\s*tv/i,
	/android\s*tv/i,
];

const VIDEO_OUT_CAPABILITY = "video_out";

// True when the receiver can play HEVC. The model name is used when the SDK reports one, and
// the device name otherwise, which carries the model name until the owner renames the device.
// A receiver that does not report video output never gets HEVC, and an unknown model gets
// H.264 so older Chromecasts always receive a stream they decode.
export function castReceiverDecodesHevc(
	receiver: CastReceiver | null,
): boolean {
	if (!receiver) return false;
	if (
		receiver.capabilities &&
		!receiver.capabilities.includes(VIDEO_OUT_CAPABILITY)
	)
		return false;
	const model = receiver.modelName || receiver.friendlyName || "";
	return HEVC_MODEL_PATTERNS.some((pattern) => pattern.test(model));
}

// The capabilities a playback session for this receiver is opened with.
export function castCapabilitiesFor(
	receiver: CastReceiver | null,
): DeviceCapabilities {
	return castReceiverDecodesHevc(receiver)
		? CHROMECAST_HEVC_CAPABILITIES
		: CHROMECAST_CAPABILITIES;
}

export interface CastAddressNote {
	// The TV can never reach this address, so casting is not attempted.
	blocking: boolean;
	message: string;
}

const PRIVATE_SUFFIXES = [
	".local",
	".lan",
	".home",
	".internal",
	".localdomain",
	".home.arpa",
	".test",
	".corp",
	".intranet",
];

function isLoopback(host: string): boolean {
	return (
		host === "localhost" ||
		host.endsWith(".localhost") ||
		host === "0.0.0.0" ||
		host === "[::1]" ||
		host === "::1" ||
		/^127\./.test(host)
	);
}

function isIpAddress(host: string): boolean {
	return /^\d{1,3}(\.\d{1,3}){3}$/.test(host) || host.startsWith("[");
}

// A plain note when the TV cannot load streams from the address this page uses.
export function castAddressNote(address: URL): CastAddressNote | null {
	const host = address.hostname.toLowerCase();
	if (isLoopback(host)) {
		return {
			blocking: true,
			message: `Kinora is open at ${host}, an address only this computer can reach. Open Kinora at the server's network address or domain, then cast again.`,
		};
	}
	const privateName =
		isIpAddress(host) ||
		!host.includes(".") ||
		PRIVATE_SUFFIXES.some((suffix) => host.endsWith(suffix));
	if (address.protocol === "https:" && privateName) {
		return {
			blocking: false,
			message: `The TV loads the video from ${host} over HTTPS. A Chromecast only accepts certificates from public certificate authorities, so a private certificate stops the video from loading. A public domain with a trusted certificate works.`,
		};
	}
	return null;
}

export class CastError extends Error {
	readonly cancelled: boolean;

	constructor(message: string, cancelled = false) {
		super(message);
		this.cancelled = cancelled;
	}
}

export interface CastItem {
	mediaType: SessionMediaType;
	mediaId: number;
}

export interface CastStart extends CastItem {
	position: number;
	audioIndex?: number | null;
	subtitleIndex?: number | null;
}

function absoluteUrl(path: string): string {
	return new URL(path, window.location.href).toString();
}

// Track ids on the receiver start at 1, so subtitle stream index 0 stays addressable.
function castTrackId(index: number): number {
	return index + 1;
}

function failedLoadMessage(): string {
	const note = castAddressNote(new URL(window.location.href));
	return (
		note?.message ??
		`The Chromecast could not load the video from ${window.location.host}. Check that the TV can reach this address.`
	);
}

let activeCast: CastController | null = null;
const activeListeners = new Set<() => void>();

function setActiveCast(controller: CastController | null): void {
	activeCast = controller;
	activeListeners.forEach((listener) => listener());
}

// The cast running in this tab, kept while the remote view is closed.
export function getActiveCast(): CastController | null {
	return activeCast;
}

export function subscribeActiveCast(listener: () => void): () => void {
	activeListeners.add(listener);
	return () => {
		activeListeners.delete(listener);
	};
}

export class CastController implements RemoteController {
	readonly kind = "chromecast" as const;
	readonly key: string;
	readonly name: string;
	private store = new SnapshotStore({
		state: null,
		receivedAt: Date.now(),
		gone: false,
	});
	private session: PlaybackSession | null = null;
	private subtitleIndex: number | null = null;
	private reportTimer: ReturnType<typeof setInterval> | null = null;
	private finished = false;
	private player: CastRemotePlayer;
	private controller: CastRemotePlayerController;
	private loadSeq = 0;

	constructor(
		private context: CastContext,
		private castSession: CastSession,
	) {
		const framework = castFramework();
		if (!framework) throw new CastError("Casting is not available.");
		this.name = castSession.getCastDevice()?.friendlyName || "Chromecast";
		this.key = `cast:${this.name}`;
		this.player = new framework.RemotePlayer();
		this.controller = new framework.RemotePlayerController(this.player);
		this.controller.addEventListener(
			framework.RemotePlayerEventType.ANY_CHANGE,
			this.onPlayerChange,
		);
		context.addEventListener(
			framework.CastContextEventType.SESSION_STATE_CHANGED,
			this.onSessionState,
		);
	}

	subscribe = (listener: () => void) => this.store.subscribe(listener);
	getSnapshot = () => this.store.get();

	private onSessionState = (event: { sessionState?: string }) => {
		const framework = castFramework();
		if (event.sessionState === framework?.SessionState.SESSION_ENDED)
			this.finish();
	};

	private onPlayerChange = () => {
		if (this.finished) return;
		const media = this.castSession.getMediaSession();
		if (
			this.player.playerState === "IDLE" &&
			media?.idleReason === "FINISHED" &&
			this.session
		) {
			this.itemFinished(this.session);
		}
		this.publish();
	};

	private itemFinished(session: PlaybackSession): void {
		reportProgress(session.playSessionId, {
			position: session.duration,
			paused: true,
			ended: true,
		}).catch(() => {});
		if (session.next && session.autoplayNext !== false) {
			void this.load({ ...session.next, position: 0 }).catch(() => {});
		}
	}

	private buildState(): RemoteState {
		const session = this.session;
		if (!session) return IDLE_STATE;
		const burnedIn = session.subtitleTracks.find(
			(track) =>
				track.index === session.selectedSubtitleIndex && !track.url,
		);
		return {
			...IDLE_STATE,
			playing: this.player.isMediaLoaded || this.player.isConnected,
			mediaType: session.media.mediaType,
			mediaId: session.media.mediaId,
			title: session.media.title,
			subtitle: session.media.subtitle,
			imageUrl: session.media.backdropUrl ?? session.media.posterUrl,
			position: this.player.currentTime || 0,
			duration: this.player.duration || session.duration,
			paused: this.player.isPaused,
			volume: this.player.volumeLevel ?? 1,
			muted: this.player.isMuted,
			audioTracks: session.audioTracks.map((track, position) => ({
				index: track.index,
				label: audioTrackLabel(track, position),
			})),
			subtitleTracks: session.subtitleTracks.map((track, position) => ({
				index: track.index,
				label: subtitleTrackLabel(track, position),
			})),
			audioIndex: session.selectedAudioIndex,
			subtitleIndex: burnedIn?.index ?? this.subtitleIndex,
			next: session.next,
		};
	}

	private publish(): void {
		this.store.set({ state: this.buildState(), receivedAt: Date.now() });
	}

	// Opens a fresh playback session for the receiver and starts it on the TV.
	async load(start: CastStart): Promise<void> {
		const chrome = chromeCast();
		if (!chrome) throw new CastError("Casting is not available.");
		const seq = ++this.loadSeq;
		const previous = this.session;
		const created = await createPlaybackSession({
			mediaType: start.mediaType,
			mediaId: start.mediaId,
			startPosition: start.position,
			...(start.audioIndex != null
				? { audioStreamIndex: start.audioIndex }
				: {}),
			...(start.subtitleIndex !== undefined
				? { subtitleStreamIndex: start.subtitleIndex }
				: {}),
			capabilities: castCapabilitiesFor(this.castSession.getCastDevice()),
		});
		if (seq !== this.loadSeq || this.finished) {
			stopPlaybackSession(created.playSessionId, start.position).catch(
				() => {},
			);
			return;
		}

		const contentType =
			created.streamType === "hls"
				? "application/x-mpegurl"
				: "video/mp4";
		const mediaInfo = new chrome.media.MediaInfo(
			absoluteUrl(created.streamUrl),
			contentType,
		);
		mediaInfo.streamType = chrome.media.StreamType.BUFFERED;
		mediaInfo.duration = created.duration;
		if (created.streamType === "hls") {
			if (chrome.media.HlsSegmentFormat)
				mediaInfo.hlsSegmentFormat = chrome.media.HlsSegmentFormat.FMP4;
			if (chrome.media.HlsVideoSegmentFormat)
				mediaInfo.hlsVideoSegmentFormat =
					chrome.media.HlsVideoSegmentFormat.FMP4;
		}
		const metadata = new chrome.media.GenericMediaMetadata();
		metadata.title = created.media.title;
		metadata.subtitle = created.media.subtitle ?? undefined;
		const image = created.media.backdropUrl ?? created.media.posterUrl;
		if (image) metadata.images = [new chrome.Image(absoluteUrl(image))];
		mediaInfo.metadata = metadata;

		const textTracks = created.subtitleTracks.filter((track) => track.url);
		mediaInfo.tracks = textTracks.map((track, position) => {
			const castTrack = new chrome.media.Track(
				castTrackId(track.index),
				chrome.media.TrackType.TEXT,
			);
			castTrack.trackContentId = absoluteUrl(track.url ?? "");
			castTrack.trackContentType = "text/vtt";
			castTrack.subtype = chrome.media.TextTrackType.SUBTITLES;
			castTrack.name = subtitleTrackLabel(track, position);
			castTrack.language = track.language ?? undefined;
			return castTrack;
		});

		const wantedText =
			start.subtitleIndex != null &&
			textTracks.some((track) => track.index === start.subtitleIndex)
				? start.subtitleIndex
				: null;
		const request = new chrome.media.LoadRequest(mediaInfo);
		request.currentTime = created.startPosition;
		request.autoplay = true;
		request.activeTrackIds =
			wantedText !== null ? [castTrackId(wantedText)] : [];

		try {
			await this.castSession.loadMedia(request);
		} catch {
			stopPlaybackSession(created.playSessionId, start.position).catch(
				() => {},
			);
			throw new CastError(failedLoadMessage());
		}
		if (previous)
			stopPlaybackSession(
				previous.playSessionId,
				this.player.currentTime || 0,
			).catch(() => {});
		this.session = created;
		this.subtitleIndex = wantedText;
		this.startReporting();
		this.publish();
	}

	private startReporting(): void {
		if (this.reportTimer) clearInterval(this.reportTimer);
		this.reportTimer = setInterval(() => {
			const session = this.session;
			if (!session || !this.player.isMediaLoaded) return;
			reportProgress(session.playSessionId, {
				position: this.player.currentTime || 0,
				paused: this.player.isPaused,
			})
				.then((answer) => {
					if (answer?.stop) this.end();
				})
				.catch(() => {});
		}, PROGRESS_INTERVAL_MS);
	}

	private current(): CastStart | null {
		const session = this.session;
		if (!session) return null;
		return {
			mediaType: session.media.mediaType,
			mediaId: session.media.mediaId,
			position: this.player.currentTime || 0,
			audioIndex: session.selectedAudioIndex,
			subtitleIndex: this.subtitleIndex,
		};
	}

	private selectSubtitle(index: number | null): Promise<void> {
		const session = this.session;
		const chrome = chromeCast();
		const current = this.current();
		if (!session || !chrome || !current) return Promise.resolve();
		const chosen =
			index === null
				? null
				: session.subtitleTracks.find((track) => track.index === index);
		const burnedIn = session.subtitleTracks.some(
			(track) =>
				track.index === session.selectedSubtitleIndex && !track.url,
		);
		// Picture subtitles are drawn into the video, so they need a new stream.
		if ((chosen && !chosen.url) || burnedIn) {
			return this.load({
				...current,
				subtitleIndex: chosen?.index ?? null,
			});
		}
		const media = this.castSession.getMediaSession();
		if (!media) return Promise.resolve();
		return new Promise<void>((resolve, reject) => {
			media.editTracksInfo(
				new chrome.media.EditTracksInfoRequest(
					chosen ? [castTrackId(chosen.index)] : [],
				),
				() => {
					this.subtitleIndex = chosen?.index ?? null;
					this.publish();
					resolve();
				},
				() =>
					reject(new CastError("The subtitle could not be changed.")),
			);
		});
	}

	async send(command: RemoteCommand): Promise<void> {
		const current = this.current();
		switch (command.command) {
			case "play":
				if (this.player.isPaused) this.controller.playOrPause();
				break;
			case "pause":
				if (!this.player.isPaused) this.controller.playOrPause();
				break;
			case "seek":
				if (command.position !== undefined) {
					this.player.currentTime = command.position;
					this.controller.seek();
				}
				break;
			case "volume":
				if (command.volume !== undefined) {
					this.player.volumeLevel = command.volume;
					this.controller.setVolumeLevel();
				}
				if (
					command.muted !== undefined &&
					command.muted !== this.player.isMuted
				)
					this.controller.muteOrUnmute();
				break;
			case "stop":
				this.end();
				break;
			case "next":
				if (this.session?.next)
					await this.load({ ...this.session.next, position: 0 });
				break;
			case "load":
				if (command.mediaType && command.mediaId)
					await this.load({
						mediaType: command.mediaType,
						mediaId: command.mediaId,
						position: command.position ?? 0,
					});
				break;
			case "audio":
				if (current && command.index !== undefined)
					await this.load({ ...current, audioIndex: command.index });
				break;
			case "subtitle":
				await this.selectSubtitle(command.index ?? null);
				break;
		}
	}

	// Stops the video on the TV and ends the cast session.
	end = (): void => {
		try {
			this.context.endCurrentSession(true);
		} catch {
			// The session already ended.
		}
		this.finish();
	};

	// The cast keeps running when the remote view closes. Only end() or the TV stops it.
	dispose = (): void => {};

	// Stops tracking a cast another controller took over, leaving the TV connected.
	retire = (): void => {
		this.finish();
	};

	private finish(): void {
		if (this.finished) return;
		this.finished = true;
		if (this.reportTimer) clearInterval(this.reportTimer);
		this.reportTimer = null;
		const framework = castFramework();
		if (framework) {
			this.controller.removeEventListener(
				framework.RemotePlayerEventType.ANY_CHANGE,
				this.onPlayerChange,
			);
			this.context.removeEventListener(
				framework.CastContextEventType.SESSION_STATE_CHANGED,
				this.onSessionState,
			);
		}
		if (this.session)
			stopPlaybackSession(
				this.session.playSessionId,
				this.player.currentTime || 0,
			).catch(() => {});
		this.store.set({ gone: true });
		if (activeCast === this) setActiveCast(null);
	}
}

// Asks for a Chromecast with the browser's device picker and starts the item on it.
export async function startCasting(start: CastStart): Promise<CastController> {
	const note = castAddressNote(new URL(window.location.href));
	if (note?.blocking) throw new CastError(note.message);
	if (!(await loadCastSdk()))
		throw new CastError("Casting is not available in this browser.");
	const framework = castFramework();
	if (!framework)
		throw new CastError("Casting is not available in this browser.");
	const context = framework.CastContext.getInstance();
	if (!context.getCurrentSession()) {
		try {
			await context.requestSession();
		} catch {
			throw new CastError("No Chromecast was chosen.", true);
		}
	}
	const castSession = context.getCurrentSession();
	if (!castSession) throw new CastError("No Chromecast was chosen.", true);
	activeCast?.retire();
	const controller = new CastController(context, castSession);
	try {
		await controller.load(start);
	} catch (error) {
		controller.end();
		throw error;
	}
	setActiveCast(controller);
	return controller;
}
