import axios from "axios";
import type { PlaybackSession, PlaybackSubtitleTrack } from "../api/playback";
import { isClientRendered } from "./subtitles/tracks";

// The subtitle the viewer picked while playing, or off, kept so that every new stream of the
// item shows the same one. Track indexes belong to one file, so another version or part of the
// item finds the track by its language and kind.
export type SubtitleChoice =
	| { off: true }
	| { off: false; fileId: number | null; track: PlaybackSubtitleTrack };

export function subtitleChoiceOf(
	session: Pick<PlaybackSession, "fileId"> | null,
	track: PlaybackSubtitleTrack | null,
): SubtitleChoice {
	return track
		? { off: false, fileId: session?.fileId ?? null, track }
		: { off: true };
}

// The subtitleStreamIndex a request for the given file sends. Null turns subtitles off, and
// undefined leaves the track to the server, since the index means nothing in another file.
export function requestedSubtitle(
	choice: SubtitleChoice | null,
	fileId: number | null | undefined,
): number | null | undefined {
	if (!choice) return undefined;
	if (choice.off) return null;
	return fileId != null && choice.fileId === fileId
		? choice.track.index
		: undefined;
}

// The track of a new session that stands for the choice, or null when it has none like it.
export function matchSubtitle(
	choice: SubtitleChoice,
	tracks: PlaybackSubtitleTrack[],
	fileId: number | null | undefined,
): PlaybackSubtitleTrack | null {
	if (choice.off) return null;
	const { track } = choice;
	if (fileId != null && choice.fileId === fileId) {
		const same = track.trackKey
			? tracks.find((entry) => entry.trackKey === track.trackKey)
			: tracks.find((entry) => entry.index === track.index);
		if (same) return same;
	}
	const sameLanguage = tracks.filter(
		(entry) => (entry.language ?? null) === (track.language ?? null),
	);
	const alike = (entry: PlaybackSubtitleTrack) =>
		(entry.forced === track.forced ? 4 : 0) +
		(!!entry.hearingImpaired === !!track.hearingImpaired ? 2 : 0) +
		(entry.title === track.title ? 1 : 0);
	return sameLanguage.reduce<PlaybackSubtitleTrack | null>(
		(best, entry) =>
			best === null || alike(entry) > alike(best) ? entry : best,
		null,
	);
}

// The session's selected subtitle track when the browser draws it, or null when the picture
// carries it or none is selected.
export function drawnSubtitleIndex(session: PlaybackSession): number | null {
	const selected = selectedTrack(session);
	return selected && isClientRendered(selected) ? selected.index : null;
}

function selectedTrack(session: PlaybackSession): PlaybackSubtitleTrack | null {
	return (
		session.subtitleTracks.find(
			(track) => track.index === session.selectedSubtitleIndex,
		) ?? null
	);
}

export interface OpenedSession {
	session: PlaybackSession;
	// The choice, naming the track of the file that opened.
	choice: SubtitleChoice | null;
	// The track the browser draws, or null for none.
	drawnIndex: number | null;
}

// Opens a session that shows the viewer's subtitle choice. open asks the server for a session
// with the given subtitleStreamIndex, and discard ends one that turned out to need another
// track in its picture. fileId is the file the session is expected to play, when known.
export async function openWithSubtitle(
	open: (subtitleStreamIndex?: number | null) => Promise<PlaybackSession>,
	discard: (session: PlaybackSession) => void,
	choice: SubtitleChoice | null,
	fileId: number | null | undefined,
): Promise<OpenedSession> {
	const requested = requestedSubtitle(choice, fileId);
	let session: PlaybackSession;
	try {
		session = await open(requested);
	} catch (error) {
		// The server picked another version, or the track's file is gone.
		const refused =
			axios.isAxiosError(error) && error.response?.status === 400;
		if (requested == null || !refused) throw error;
		session = await open();
	}
	const asSelected = (): OpenedSession => ({
		session,
		choice,
		drawnIndex: drawnSubtitleIndex(session),
	});
	if (!choice || choice.off) return asSelected();
	const wanted = matchSubtitle(
		choice,
		session.subtitleTracks,
		session.fileId,
	);
	if (!wanted) return asSelected();
	choice = subtitleChoiceOf(session, wanted);
	if (wanted.index === session.selectedSubtitleIndex) return asSelected();
	const selected = selectedTrack(session);
	if (isClientRendered(wanted) && (!selected || isClientRendered(selected)))
		return { session, choice, drawnIndex: wanted.index };
	discard(session);
	session = await open(wanted.index);
	return asSelected();
}
