// Detects what this browser can decode, so the server can choose between direct play,
// remux and conversion. Codec probes are cached per browser in localStorage. Screen size
// and the display's dynamic range are read fresh each time because they change when the
// window moves to another monitor.

export interface DeviceCapabilities {
	videoCodecs: string[];
	audioCodecs: string[];
	containers: string[];
	nativeHls: boolean;
	mse: boolean;
	hdr: { hdr10: boolean; hlg: boolean; dolbyVision: boolean };
	// What the browser decodes whatever the screen shows, which the preferHdr mode plays.
	hdrDecode?: { hdr10: boolean; hlg: boolean; dolbyVision: boolean };
	maxHeight: number;
	maxAudioChannels: number;
}

// Codec strings probed for each codec name the server understands. A codec counts as
// supported when any of its strings is.
const VIDEO_CODEC_TYPES: Record<string, string[]> = {
	h264: [
		'video/mp4; codecs="avc1.640028"',
		'video/mp4; codecs="avc1.42E01E"',
	],
	hevc: [
		'video/mp4; codecs="hvc1.1.6.L120.90"',
		'video/mp4; codecs="hev1.1.6.L120.90"',
	],
	av1: ['video/mp4; codecs="av01.0.08M.08"'],
	vp9: [
		'video/webm; codecs="vp09.00.10.08"',
		'video/mp4; codecs="vp09.00.10.08"',
	],
};

const AUDIO_CODEC_TYPES: Record<string, string[]> = {
	aac: ['audio/mp4; codecs="mp4a.40.2"'],
	mp3: ["audio/mpeg", 'audio/mp4; codecs="mp3"'],
	opus: ['audio/webm; codecs="opus"', 'audio/mp4; codecs="opus"'],
	flac: ["audio/flac", 'audio/mp4; codecs="flac"'],
	alac: ['audio/mp4; codecs="alac"'],
	ac3: ['audio/mp4; codecs="ac-3"'],
	eac3: ['audio/mp4; codecs="ec-3"'],
	vorbis: ['audio/webm; codecs="vorbis"', "audio/ogg; codecs=vorbis"],
	pcm: ['audio/wav; codecs="1"'],
};

const CONTAINER_TYPES: Record<string, string[]> = {
	mp4: ["video/mp4"],
	webm: ["video/webm"],
	mkv: ["video/x-matroska", "video/matroska"],
};

const HLS_TYPE = "application/vnd.apple.mpegurl";

// Probe configurations for HDR decoding. Each lists codec strings that can carry the format.
const HDR10_TYPES = [
	'video/mp4; codecs="hvc1.2.4.L153.B0"',
	'video/mp4; codecs="av01.0.13M.10.0.110.09.16.09.0"',
	'video/webm; codecs="vp09.02.10.10.01.09.16.09.01"',
];
const HLG_TYPES = [
	'video/mp4; codecs="hvc1.2.4.L153.B0"',
	'video/mp4; codecs="av01.0.13M.10.0.110.09.18.09.0"',
];
const DOLBY_VISION_TYPES = [
	'video/mp4; codecs="dvh1.05.06"',
	'video/mp4; codecs="dvhe.05.06"',
	'video/mp4; codecs="dvh1.08.06"',
];

// Standard heights the server converts to. The screen is matched to the smallest one
// that covers it.
const HEIGHT_TIERS = [480, 720, 1080, 1440, 2160];

// Bump when the probe lists change so cached results from older code are discarded.
const CACHE_VERSION = 1;
const CACHE_KEY = "kinora.playbackCapabilities";

interface CachedProbe {
	version: number;
	userAgent: string;
	probe: CodecProbe;
}

// The parts of the capabilities that depend only on the browser build.
export interface CodecProbe {
	videoCodecs: string[];
	audioCodecs: string[];
	containers: string[];
	nativeHls: boolean;
	mse: boolean;
	hdrDecode: { hdr10: boolean; hlg: boolean; dolbyVision: boolean };
	maxAudioChannels: number;
}

type MediaSourceLike = { isTypeSupported(type: string): boolean };

// Safari on iPhone exposes ManagedMediaSource in place of MediaSource. hls.js uses either.
function mediaSourceClass(): MediaSourceLike | null {
	const scope = globalThis as unknown as {
		MediaSource?: MediaSourceLike;
		ManagedMediaSource?: MediaSourceLike;
	};
	return scope.MediaSource ?? scope.ManagedMediaSource ?? null;
}

function mseSupports(type: string): boolean {
	const source = mediaSourceClass();
	if (!source || typeof source.isTypeSupported !== "function") return false;
	try {
		return source.isTypeSupported(type);
	} catch {
		return false;
	}
}

function elementSupports(element: HTMLMediaElement, type: string): boolean {
	try {
		return element.canPlayType(type) !== "";
	} catch {
		return false;
	}
}

async function decodes(
	configuration: MediaDecodingConfiguration,
): Promise<boolean> {
	const capabilities = (
		navigator as Navigator & { mediaCapabilities?: MediaCapabilities }
	).mediaCapabilities;
	if (!capabilities?.decodingInfo) return false;
	try {
		const info = await capabilities.decodingInfo(configuration);
		return info.supported;
	} catch {
		return false;
	}
}

// A 4K stream at a typical HDR bitrate, with the HDR fields the browser checks.
function hdrConfiguration(
	contentType: string,
	transferFunction: "pq" | "hlg",
	withMetadata: boolean,
	useMse: boolean,
): MediaDecodingConfiguration {
	return {
		type: useMse ? "media-source" : "file",
		video: {
			contentType,
			width: 3840,
			height: 2160,
			bitrate: 20_000_000,
			framerate: 24,
			colorGamut: "rec2020",
			transferFunction,
			...(withMetadata ? { hdrMetadataType: "smpteSt2086" } : {}),
		},
	} as MediaDecodingConfiguration;
}

async function anyDecodes(
	types: string[],
	transferFunction: "pq" | "hlg",
	withMetadata: boolean,
	useMse: boolean,
	element: HTMLMediaElement,
): Promise<boolean> {
	for (const type of types) {
		const playable = useMse
			? mseSupports(type)
			: elementSupports(element, type);
		if (!playable) continue;
		if (
			await decodes(
				hdrConfiguration(type, transferFunction, withMetadata, useMse),
			)
		)
			return true;
	}
	return false;
}

// Output channels of the default audio device. Browsers report 2 for stereo outputs and
// the real count for surround receivers and HDMI outputs.
function outputChannels(): number {
	const AudioContextClass =
		globalThis.AudioContext ??
		(globalThis as unknown as { webkitAudioContext?: typeof AudioContext })
			.webkitAudioContext;
	if (!AudioContextClass) return 2;
	try {
		const context = new AudioContextClass();
		const channels = context.destination.maxChannelCount;
		void context.close().catch(() => {});
		if (channels >= 8) return 8;
		if (channels >= 6) return 6;
		return 2;
	} catch {
		return 2;
	}
}

export async function probeCodecs(): Promise<CodecProbe> {
	const video = document.createElement("video");
	const audio = document.createElement("audio");
	const mse = mediaSourceClass() !== null;

	// Converted and remuxed streams go through MediaSource when it exists, so a video codec
	// counts only when MediaSource accepts it. Without MediaSource the video element plays
	// everything itself.
	const videoCodecs = Object.entries(VIDEO_CODEC_TYPES)
		.filter(([, types]) =>
			types.some((type) =>
				mse ? mseSupports(type) : elementSupports(video, type),
			),
		)
		.map(([name]) => name);

	// Music plays straight through the audio element, so an audio codec counts when either
	// path accepts it.
	const audioCodecs = Object.entries(AUDIO_CODEC_TYPES)
		.filter(([, types]) =>
			types.some(
				(type) => mseSupports(type) || elementSupports(audio, type),
			),
		)
		.map(([name]) => name);

	const containers = Object.entries(CONTAINER_TYPES)
		.filter(([, types]) =>
			types.some((type) => elementSupports(video, type)),
		)
		.map(([name]) => name);

	const [hdr10, hlg, dolbyVision] = await Promise.all([
		anyDecodes(HDR10_TYPES, "pq", true, mse, video),
		anyDecodes(HLG_TYPES, "hlg", false, mse, video),
		anyDecodes(DOLBY_VISION_TYPES, "pq", true, mse, video),
	]);

	return {
		videoCodecs,
		audioCodecs,
		containers,
		nativeHls: elementSupports(video, HLS_TYPE),
		mse,
		hdrDecode: { hdr10, hlg, dolbyVision },
		maxAudioChannels: outputChannels(),
	};
}

function readCachedProbe(): CodecProbe | null {
	try {
		const raw = localStorage.getItem(CACHE_KEY);
		if (!raw) return null;
		const cached = JSON.parse(raw) as CachedProbe;
		if (
			cached.version !== CACHE_VERSION ||
			cached.userAgent !== navigator.userAgent
		)
			return null;
		return cached.probe;
	} catch {
		return null;
	}
}

function writeCachedProbe(probe: CodecProbe): void {
	try {
		const cached: CachedProbe = {
			version: CACHE_VERSION,
			userAgent: navigator.userAgent,
			probe,
		};
		localStorage.setItem(CACHE_KEY, JSON.stringify(cached));
	} catch {
		// Storage can be full or blocked. The probe runs again next time.
	}
}

// The smallest standard height that covers the screen's short side in device pixels.
export function screenMaxHeight(): number {
	const ratio = globalThis.devicePixelRatio || 1;
	const width = (globalThis.screen?.width || 1920) * ratio;
	const height = (globalThis.screen?.height || 1080) * ratio;
	const shortSide = Math.min(width, height);
	return (
		HEIGHT_TIERS.find((tier) => shortSide <= tier) ??
		HEIGHT_TIERS[HEIGHT_TIERS.length - 1]
	);
}

export function displaySupportsHdr(): boolean {
	try {
		return (
			globalThis.matchMedia?.("(dynamic-range: high)").matches ?? false
		);
	} catch {
		return false;
	}
}

export function buildCapabilities(probe: CodecProbe): DeviceCapabilities {
	const hdrDisplay = displaySupportsHdr();
	return {
		videoCodecs: probe.videoCodecs,
		audioCodecs: probe.audioCodecs,
		containers: probe.containers,
		nativeHls: probe.nativeHls,
		mse: probe.mse,
		hdr: {
			hdr10: hdrDisplay && probe.hdrDecode.hdr10,
			hlg: hdrDisplay && probe.hdrDecode.hlg,
			dolbyVision: hdrDisplay && probe.hdrDecode.dolbyVision,
		},
		hdrDecode: { ...probe.hdrDecode },
		maxHeight: screenMaxHeight(),
		maxAudioChannels: probe.maxAudioChannels,
	};
}

let pendingProbe: Promise<CodecProbe> | null = null;

// Capabilities of this browser on its current screen. The codec probe runs once per
// browser build and is reused from localStorage afterwards.
export async function detectCapabilities(): Promise<DeviceCapabilities> {
	const cached = readCachedProbe();
	if (cached) return buildCapabilities(cached);
	if (!pendingProbe) {
		pendingProbe = probeCodecs()
			.then((probe) => {
				writeCachedProbe(probe);
				return probe;
			})
			.finally(() => {
				pendingProbe = null;
			});
	}
	return buildCapabilities(await pendingProbe);
}

export const CAPABILITIES_CACHE_KEY = CACHE_KEY;
