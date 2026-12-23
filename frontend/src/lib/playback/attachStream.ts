import type { PlaybackSession } from "../api/playback";
import { dispatchStreamProblem, streamProblemOf } from "./streamProblems";

export interface AttachOptions {
	// Position in seconds the media seeks to once it is ready.
	startPosition: number;
	// Called once with a plain message when the stream cannot continue. The kind is network when
	// it stopped loading, and decode when the browser gave up decoding it, which a fresh session
	// at the same position often clears.
	onFatalError: (
		message: string,
		status?: number,
		kind?: "network" | "decode",
	) => void;
	// Called when hls.js has read a stream with several variants, with a way to pin one.
	onLevels?: (levels: StreamLevel[], control: LevelControl) => void;
	// Called with the index of the variant playing after each switch.
	onLevelSwitched?: (index: number) => void;
	// Called once for a stream played through hls.js, with a reader of its live figures.
	onStatsSource?: (source: StreamStatsSource) => void;
}

// Live figures of a stream played through hls.js, for the player's stats overlay.
export interface HlsStatsSnapshot {
	// hls.js's estimate of the connection's speed, in bits per second.
	bandwidthEstimate: number | null;
	// The variant playing and how many there are.
	level: number | null;
	levelCount: number;
	levelHeight: number | null;
	levelBitrate: number | null;
	// Sequence numbers of the segment playing and the last one downloaded.
	playingSegment: number | null;
	loadedSegment: number | null;
	// Size and download time of the last segment, for its throughput.
	lastSegmentBytes: number | null;
	lastSegmentMs: number | null;
}

export interface StreamStatsSource {
	read(): HlsStatsSnapshot;
}

interface FragmentData {
	sn?: number | string;
	stats?: {
		loaded?: number;
		loading?: { start?: number; end?: number };
	};
}

// One variant of an adaptive stream, as hls.js lists it.
export interface StreamLevel {
	index: number;
	height: number | null;
	bitrate: number;
}

export interface LevelControl {
	// Pins a variant by its index, or picks by measured bandwidth again with -1.
	setLevel(index: number): void;
}

// A loaded hls.js instance. Typed loosely so the library stays out of the main bundle.
interface HlsInstance {
	loadSource(url: string): void;
	attachMedia(media: HTMLMediaElement): void;
	recoverMediaError(): void;
	destroy(): void;
	startLoad(startPosition?: number): void;
	levels: Array<{ height?: number; bitrate: number }>;
	startLevel: number;
	currentLevel: number;
	bandwidthEstimate?: number;
	on(
		event: string,
		handler: (
			event: string,
			data: {
				fatal: boolean;
				type: string;
				details?: string;
				response?: { code?: number };
				level?: number;
				frag?: FragmentData;
			},
		) => void,
	): void;
}

const HLS_MIME = "application/vnd.apple.mpegurl";

// hls.js settings for a VOD stream. The forward buffer holds maxBufferSize bytes of the
// playing variant, at least maxBufferLength seconds and at most maxMaxBufferLength seconds.
// Sized in bytes, a high bitrate remux stays inside the browser's MediaSource memory limit.
// A buffer sized in seconds overruns that limit, and every append the browser refuses is a
// segment downloaded again. The cap in seconds keeps a low bitrate stream from converting
// and sending minutes ahead for a viewer who may stop early. Media already played is
// released after backBufferLength seconds. The first segment is requested together with
// the playlist, and there is no bandwidth test to wait for. An adaptive stream starts on
// its highest variant, see attachStream.
export const HLS_BUFFER_CONFIG = {
	enableWorker: true,
	maxBufferLength: 4,
	maxMaxBufferLength: 30,
	maxBufferSize: 60 * 1000 * 1000,
	backBufferLength: 30,
	startFragPrefetch: true,
	testBandwidth: false,
	lowLatencyMode: false,
} as const;

// Starts loading hls.js before a session needs it, so the download overlaps the session
// request rather than following it.
export function preloadHls(): void {
	void import("hls.js").catch(() => {});
}

function seekWhenReady(media: HTMLMediaElement, position: number): () => void {
	if (position <= 0) return () => {};
	const seek = () => {
		media.currentTime = position;
	};
	if (media.readyState >= 1) {
		seek();
		return () => {};
	}
	media.addEventListener("loadedmetadata", seek, { once: true });
	return () => media.removeEventListener("loadedmetadata", seek);
}

// Points a media element at a session's stream. File streams and native HLS (Safari
// without MediaSource) play through the element itself. Other HLS streams play through
// hls.js, which loads on first use. Returns a function that detaches the stream.
export async function attachStream(
	media: HTMLMediaElement,
	session: Pick<PlaybackSession, "streamType" | "streamUrl">,
	options: AttachOptions,
): Promise<() => void> {
	const clearSource = () => {
		media.removeAttribute("src");
		try {
			media.load();
		} catch {
			// jsdom and some browsers throw when loading an empty source.
		}
	};

	if (session.streamType === "file") {
		media.src = session.streamUrl;
		const cancelSeek = seekWhenReady(media, options.startPosition);
		return () => {
			cancelSeek();
			clearSource();
		};
	}

	const { default: Hls } = await import("hls.js");
	if (Hls.isSupported()) {
		const startPosition =
			options.startPosition > 0 ? options.startPosition : -1;
		const hls = new Hls({
			startPosition,
			...HLS_BUFFER_CONFIG,
			autoStartLoad: false,
		}) as unknown as HlsInstance;
		// Loading starts once the manifest is read, on its highest variant. Lower variants of
		// an adaptive stream are converted only after bandwidth shows they are needed.
		hls.on(Hls.Events.MANIFEST_PARSED, () => {
			const levels = hls.levels.map((level, index) => ({
				index,
				height: level.height || null,
				bitrate: level.bitrate,
			}));
			if (levels.length > 1) {
				const top = levels.reduce((best, level) =>
					level.bitrate > best.bitrate ? level : best,
				);
				hls.startLevel = top.index;
				options.onLevels?.(levels, {
					setLevel: (index) => {
						hls.currentLevel = index;
					},
				});
			}
			// hls.js reads config.startPosition only when it starts loading by itself. A call
			// without a position loads from the start, so the position is passed again here.
			hls.startLoad(startPosition);
		});
		if (options.onStatsSource) {
			const figures = {
				playingSegment: null as number | null,
				loadedSegment: null as number | null,
				lastSegmentBytes: null as number | null,
				lastSegmentMs: null as number | null,
			};
			const segmentNumber = (frag?: FragmentData) =>
				typeof frag?.sn === "number" ? frag.sn : null;
			hls.on(Hls.Events.FRAG_LOADED, (_event, data) => {
				const number = segmentNumber(data.frag);
				if (number === null) return;
				figures.loadedSegment = number;
				const loading = data.frag?.stats?.loading;
				figures.lastSegmentBytes = data.frag?.stats?.loaded ?? null;
				figures.lastSegmentMs =
					loading?.start !== undefined && loading.end !== undefined
						? Math.max(0, loading.end - loading.start)
						: null;
			});
			hls.on(Hls.Events.FRAG_CHANGED, (_event, data) => {
				const number = segmentNumber(data.frag);
				if (number !== null) figures.playingSegment = number;
			});
			options.onStatsSource({
				read: () => {
					const level =
						hls.currentLevel >= 0 ? hls.currentLevel : null;
					const variant =
						level !== null ? hls.levels[level] : undefined;
					return {
						...figures,
						bandwidthEstimate:
							typeof hls.bandwidthEstimate === "number" &&
							Number.isFinite(hls.bandwidthEstimate)
								? hls.bandwidthEstimate
								: null,
						level,
						levelCount: hls.levels.length,
						levelHeight: variant?.height || null,
						levelBitrate: variant?.bitrate || null,
					};
				},
			});
		}
		hls.on(Hls.Events.LEVEL_SWITCHED, (_event, data) => {
			if (typeof data.level === "number") {
				options.onLevelSwitched?.(data.level);
			}
		});
		let recoveredMedia = false;
		hls.on(Hls.Events.ERROR, (_event, data) => {
			dispatchStreamProblem(media, streamProblemOf(data));
			if (!data.fatal) return;
			// A media decode error usually clears after one recovery attempt.
			if (data.type === Hls.ErrorTypes.MEDIA_ERROR && !recoveredMedia) {
				recoveredMedia = true;
				hls.recoverMediaError();
				return;
			}
			const status = data.response?.code;
			if (status === 410) {
				options.onFatalError(
					"This playback session has ended. Start it again to keep watching.",
					410,
				);
			} else if (data.type === Hls.ErrorTypes.NETWORK_ERROR) {
				options.onFatalError(
					"The stream stopped loading. Check the connection and try again.",
					status,
					"network",
				);
			} else {
				options.onFatalError(
					"This browser could not decode the stream.",
					status,
					data.type === Hls.ErrorTypes.MEDIA_ERROR
						? "decode"
						: undefined,
				);
			}
		});
		hls.loadSource(session.streamUrl);
		hls.attachMedia(media);
		return () => {
			hls.destroy();
			clearSource();
		};
	}

	if (media.canPlayType(HLS_MIME) !== "") {
		media.src = session.streamUrl;
		const cancelSeek = seekWhenReady(media, options.startPosition);
		return () => {
			cancelSeek();
			clearSource();
		};
	}

	options.onFatalError("This browser cannot play streamed video.");
	return () => {};
}
