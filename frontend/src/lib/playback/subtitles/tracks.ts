import type { PlaybackSubtitleTrack } from "../../api/playback";
import { languageName } from "../labels";

// Where a subtitle track gets drawn. "vtt" uses a <track> element, "ass" uses JASSUB,
// "pgs" uses the PGS canvas renderer and "burn" needs the server to draw it into the video.
export type SubtitleRenderMode = "vtt" | "ass" | "pgs" | "burn";

export function renderModeFor(
	track: PlaybackSubtitleTrack,
): SubtitleRenderMode {
	if (track.assUrl) return "ass";
	if (track.supUrl) return "pgs";
	if (track.url ?? track.vttUrl) return "vtt";
	return "burn";
}

// True when the browser draws the track itself, with no new stream from the server.
export function isClientRendered(track: PlaybackSubtitleTrack): boolean {
	return renderModeFor(track) !== "burn";
}

// The WebVTT link of a track, from the current or the older field name.
export function vttUrlOf(track: PlaybackSubtitleTrack): string | null {
	return track.url ?? track.vttUrl ?? null;
}

// The query value that names how many bytes of a downloading file a subtitle inside it is
// read from. Only the links of those tracks carry it.
const READABLE_BYTES = /([?&]r=)\d+/;

// Tracks with the links of subtitles inside a downloading file moved to read the given
// number of bytes. Other tracks are returned as they are.
export function withReadableBytes(
	tracks: PlaybackSubtitleTrack[],
	bytes: number | null,
): PlaybackSubtitleTrack[] {
	if (bytes === null) return tracks;
	const move = <T extends string | null | undefined>(url: T): T =>
		(url
			? url.replace(READABLE_BYTES, `$1${Math.floor(bytes)}`)
			: url) as T;
	return tracks.map((track) => {
		const url = vttUrlOf(track);
		if (track.external || !url || !READABLE_BYTES.test(url)) return track;
		return { ...track, url: move(track.url), vttUrl: move(track.vttUrl) };
	});
}

const HEARING_IMPAIRED_TITLE = /\b(sdh|cc|hearing impaired)\b/i;
const SYNCED_TITLE = /\bsynced\b/i;

export function isHearingImpaired(track: PlaybackSubtitleTrack): boolean {
	return (
		track.hearingImpaired === true ||
		HEARING_IMPAIRED_TITLE.test(track.title ?? "")
	);
}

// Short tags shown beside a track name in the subtitle menu.
export function trackBadges(track: PlaybackSubtitleTrack): string[] {
	const badges: string[] = [];
	if (track.forced) badges.push("Forced");
	if (isHearingImpaired(track)) badges.push("SDH");
	if (SYNCED_TITLE.test(track.title ?? "")) badges.push("Synced");
	const mode = renderModeFor(track);
	if (mode === "ass") badges.push("Styled");
	if (mode === "pgs") badges.push("Picture");
	if (mode === "burn") badges.push("Drawn by the server");
	if (track.external) badges.push("External");
	if (track.default) badges.push("Default");
	return badges;
}

// Short names of subtitle formats by codec, shown as a secondary tag.
const FORMAT_NAMES: Record<string, string> = {
	subrip: "SRT",
	srt: "SRT",
	ass: "ASS",
	ssa: "SSA",
	webvtt: "WebVTT",
	vtt: "WebVTT",
	mov_text: "MP4 text",
	text: "Text",
	ttml: "TTML",
	hdmv_pgs_subtitle: "PGS",
	pgssub: "PGS",
	dvd_subtitle: "VobSub",
	dvdsub: "VobSub",
	dvb_subtitle: "DVB",
	dvbsub: "DVB",
};

// The file format of a track, such as "SRT" or "PGS", or null when unknown.
export function subtitleFormatName(
	track: PlaybackSubtitleTrack,
): string | null {
	const codec = track.codec?.trim().toLowerCase();
	if (codec) return FORMAT_NAMES[codec] ?? codec.toUpperCase();
	if (track.format === "ass") return "ASS";
	if (track.format === "pgs") return "PGS";
	if (track.format === "vobsub") return "VobSub";
	return null;
}

// Titles that only repeat the codec, or only name a flag the badges already show, which
// say nothing on their own.
const CODEC_TITLE =
	/^(subrip|srt|ass|ssa|webvtt|vtt|mov_text|text|ttml|pgs|hdmv_pgs_subtitle|vobsub|dvd_subtitle|dvb_subtitle|subtitles?)$/i;
const FLAG_TITLE = /^(sdh|cc|hi|forced|hearing impaired|full|default)$/i;

// The name of a track, from its title when the title says something, otherwise from its
// language and its forced and SDH flags. The codec is never part of the name.
export function trackName(
	track: PlaybackSubtitleTrack,
	position: number,
): string {
	const language = languageName(track.language);
	const title = track.title?.trim();
	if (
		title &&
		title.toLowerCase() !== language?.toLowerCase() &&
		!CODEC_TITLE.test(title) &&
		!FLAG_TITLE.test(title)
	)
		return title;
	const flags = [
		track.forced ? "Forced" : null,
		isHearingImpaired(track) ? "SDH" : null,
	].filter(Boolean);
	if (language) return [language, ...flags].join(" ");
	return [`Track ${position + 1}`, ...flags].join(" ");
}

// The names of a language group's tracks, numbered where two would read the same.
export function groupTrackNames(tracks: PlaybackSubtitleTrack[]): string[] {
	const names = tracks.map((track, position) => trackName(track, position));
	const totals = new Map<string, number>();
	for (const name of names) totals.set(name, (totals.get(name) ?? 0) + 1);
	const seen = new Map<string, number>();
	return names.map((name) => {
		if ((totals.get(name) ?? 0) < 2) return name;
		const count = (seen.get(name) ?? 0) + 1;
		seen.set(name, count);
		return count === 1 ? name : `${name} ${count}`;
	});
}

export interface SubtitleLanguageGroup {
	// Language code, or "" for tracks without one.
	language: string;
	label: string;
	tracks: PlaybackSubtitleTrack[];
}

// Groups tracks by language, keeping the order the languages first appear in. Tracks
// without a language go last.
export function groupTracksByLanguage(
	tracks: PlaybackSubtitleTrack[],
): SubtitleLanguageGroup[] {
	const groups = new Map<string, SubtitleLanguageGroup>();
	for (const track of tracks) {
		const label = languageName(track.language);
		const key = label ? (track.language ?? "") : "";
		let group = groups.get(key);
		if (!group) {
			group = { language: key, label: label ?? "Other", tracks: [] };
			groups.set(key, group);
		}
		group.tracks.push(track);
	}
	const ordered = [...groups.values()];
	return [
		...ordered.filter((group) => group.language !== ""),
		...ordered.filter((group) => group.language === ""),
	];
}

// Adds tracks found after the session started, replacing any with the same index.
export function mergeTracks(
	sessionTracks: PlaybackSubtitleTrack[],
	addedTracks: PlaybackSubtitleTrack[],
): PlaybackSubtitleTrack[] {
	const added = new Map(addedTracks.map((track) => [track.index, track]));
	const merged = sessionTracks.map(
		(track) => added.get(track.index) ?? track,
	);
	const known = new Set(sessionTracks.map((track) => track.index));
	for (const track of addedTracks) {
		if (!known.has(track.index)) merged.push(track);
	}
	return merged;
}
