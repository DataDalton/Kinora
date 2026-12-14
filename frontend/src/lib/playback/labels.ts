import type {
	PlaybackAudioTrack,
	PlaybackMethod,
	PlaybackSubtitleTrack,
} from "../api/playback";

let languageNames: Intl.DisplayNames | null = null;

// The English name of a language code from the file, such as "jpn" or "en".
export function languageName(code: string | null | undefined): string | null {
	if (!code || code === "und") return null;
	try {
		languageNames ??= new Intl.DisplayNames(["en"], { type: "language" });
		return languageNames.of(code) ?? code.toUpperCase();
	} catch {
		return code.toUpperCase();
	}
}

export function channelLabel(
	channels: number | null | undefined,
): string | null {
	if (!channels) return null;
	if (channels === 1) return "Mono";
	if (channels === 2) return "Stereo";
	if (channels === 6) return "5.1";
	if (channels === 8) return "7.1";
	return `${channels} channels`;
}

function joinParts(parts: Array<string | null | undefined>): string {
	return parts.filter(Boolean).join(" · ");
}

export function audioTrackLabel(
	track: PlaybackAudioTrack,
	position: number,
): string {
	const language = languageName(track.language);
	const title = track.title && track.title !== language ? track.title : null;
	return (
		joinParts([
			language,
			title,
			track.codec?.toUpperCase(),
			channelLabel(track.channels),
		]) || `Track ${position + 1}`
	);
}

// Listener facing names of audio codecs, keyed by the codec names ffprobe reports.
const AUDIO_CODEC_NAMES: Record<string, string> = {
	aac: "AAC",
	ac3: "Dolby Digital",
	eac3: "Dolby Digital Plus",
	truehd: "Dolby TrueHD",
	dts: "DTS",
	flac: "FLAC",
	opus: "Opus",
	vorbis: "Vorbis",
	mp3: "MP3",
	pcm_s16le: "PCM",
	pcm_s24le: "PCM",
	alac: "ALAC",
};

export function audioCodecName(
	codec: string | null | undefined,
): string | null {
	if (!codec) return null;
	return AUDIO_CODEC_NAMES[codec.toLowerCase()] ?? codec.toUpperCase();
}

// Titles that only repeat the codec or channel layout, which the secondary line already shows.
const AUDIO_TECHNICAL_TITLE =
	/^(?:[\s.\-_:/|()[\]]|aac|e?ac-?3|dd\+?|dolby|digital|plus|true ?hd|atmos|dts(?:-?hd)?|ma|flac|opus|pcm|lpcm|mp3|stereo|mono|surround|\d(?:\.\d)?(?:ch)?|channels?)+$/i;

// The main name of an audio track, such as "English" or "Director's commentary".
export function audioTrackName(
	track: PlaybackAudioTrack,
	position: number,
): string {
	const language = languageName(track.language);
	const title = track.title?.trim() || null;
	const meaningful =
		title &&
		title.toLowerCase() !== language?.toLowerCase() &&
		!AUDIO_TECHNICAL_TITLE.test(title);
	if (meaningful) return title;
	return language ?? `Track ${position + 1}`;
}

// The small line under an audio track's name, with its language, channels and codec.
export function audioTrackDetail(
	track: PlaybackAudioTrack,
	name: string,
): string {
	const language = languageName(track.language);
	return joinParts([
		language && language !== name ? language : null,
		channelLabel(track.channels),
		audioCodecName(track.codec),
	]);
}

export function subtitleTrackLabel(
	track: PlaybackSubtitleTrack,
	position: number,
): string {
	const language = languageName(track.language);
	const title = track.title && track.title !== language ? track.title : null;
	return (
		joinParts([
			language,
			title,
			track.forced ? "Forced" : null,
			track.external ? "External" : null,
		]) || `Subtitles ${position + 1}`
	);
}

export const METHOD_LABELS: Record<
	PlaybackMethod,
	{ title: string; description: string }
> = {
	direct: {
		title: "Direct play",
		description: "The file plays exactly as stored.",
	},
	remux: {
		title: "Remux",
		description:
			"The video and audio are copied into a container this browser plays, with no conversion.",
	},
	audio: {
		title: "Audio conversion",
		description:
			"The video plays as stored and the audio is converted for this device.",
	},
	transcode: {
		title: "Conversion",
		description:
			"The server converts the video for this device as it plays.",
	},
};

// Height caps offered in the quality menu, highest first.
export const QUALITY_HEIGHTS = [2160, 1080, 720, 480];

export function qualityLabel(height: number): string {
	return height === 2160 ? "4K (2160p)" : `${height}p`;
}

// Playback rates from a quarter to three times, in quarter steps.
export const PLAYBACK_SPEEDS = Array.from(
	{ length: 12 },
	(_, step) => (step + 1) * 0.25,
);

export function speedLabel(speed: number): string {
	return speed === 1 ? "Normal" : `${speed}x`;
}
