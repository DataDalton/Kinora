"use client";

import { useCallback, useEffect, useMemo, useRef } from "react";
import {
	createPartialSession,
	getPartialStatus,
	type PartialMediaType,
} from "@/lib/api/libraryTieIns";
import {
	createPlaybackSession,
	type PlaybackSession,
	type PlaybackSessionRequest,
} from "@/lib/api/playback";

// How often a session on a downloading file asks whether the import finished.
export const PARTIAL_STATUS_MS = 10_000;

// The subtitles inside a downloading file are read again once this many more bytes arrived,
// and at least this share of the file, so a large file is read a bounded number of times.
export const SUBTITLE_REREAD_BYTES = 32 * 1024 * 1024;
export const SUBTITLE_REREAD_SHARE = 1 / 16;

// How many bytes the subtitles inside a downloading file should be read from, given what they
// were read from last and what has arrived. Stays at loaded until enough more arrived, and
// moves to the whole file as soon as it is complete.
export function nextReadableBytes(
	loaded: number,
	available: number | null,
	size: number,
): number {
	if (available === null || available <= loaded) return loaded;
	if (size > 0 && available >= size) return size;
	const step = Math.max(SUBTITLE_REREAD_BYTES, size * SUBTITLE_REREAD_SHARE);
	return available - loaded >= step ? available : loaded;
}

export function isPartialSession(session: PlaybackSession | null): boolean {
	return !!session && "partial" in session && !!session.partial;
}

// Opens sessions on the file of a release that is still downloading while whileDownloading
// holds, and on the library file once the import finished.
export function usePartialPlayback(whileDownloading: boolean) {
	const activeRef = useRef(whileDownloading);
	const createSession = useCallback(
		(request: PlaybackSessionRequest): Promise<PlaybackSession> =>
			activeRef.current && request.mediaType !== "track"
				? createPartialSession({
						...request,
						mediaType: request.mediaType as PartialMediaType,
					})
				: createPlaybackSession(request),
		[],
	);
	return useMemo(() => ({ activeRef, createSession }), [createSession]);
}

// Moves a session on a downloading file to the imported file once the import finished, at
// the same position. Asks the server while the session plays, which also keeps the stream
// service's view of the downloaded pieces current, and passes on how many bytes the
// subtitles inside the file can be read from now.
export function usePartialSwitch(
	partial: ReturnType<typeof usePartialPlayback>,
	session: PlaybackSession | null,
	onImported: () => void,
	onSubtitleBytes?: (bytes: number) => void,
): void {
	const onImportedRef = useRef(onImported);
	const onSubtitleBytesRef = useRef(onSubtitleBytes);
	useEffect(() => {
		onImportedRef.current = onImported;
		onSubtitleBytesRef.current = onSubtitleBytes;
	});
	const playSessionId = isPartialSession(session)
		? session!.playSessionId
		: null;
	useEffect(() => {
		if (!playSessionId) return;
		let stopped = false;
		const check = async () => {
			try {
				const status = await getPartialStatus(playSessionId);
				if (!stopped && status.imported) {
					stopped = true;
					partial.activeRef.current = false;
					onImportedRef.current();
				} else if (
					!stopped &&
					typeof status.subtitleBytes === "number"
				) {
					onSubtitleBytesRef.current?.(status.subtitleBytes);
				}
			} catch {
				// The next check asks again.
			}
		};
		const timer = window.setInterval(() => void check(), PARTIAL_STATUS_MS);
		return () => {
			stopped = true;
			window.clearInterval(timer);
		};
	}, [playSessionId, partial]);
}
