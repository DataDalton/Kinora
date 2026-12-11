"use client";

import { useEffect, type RefObject } from "react";
import {
	reportPlaybackProblem,
	type HealthReportKind,
} from "@/lib/api/libraryTieIns";
import type { PlaybackSession } from "@/lib/api/playback";
import {
	STREAM_PROBLEM_EVENT,
	type StreamProblem,
} from "@/lib/playback/streamProblems";

// Playback that waits for data this long while it should be playing counts as a stall.
export const STALL_REPORT_MS = 20_000;

// Reports problems the file of a session may cause, so a release that fails for several
// viewers gets flagged for its replacement. Decode errors of the media element, broken
// segments and unrecoverable decode errors of hls.js, and long stalls are each reported once
// per session. Network trouble is left out.
export function useFileHealthReports(
	videoRef: RefObject<HTMLVideoElement | null>,
	session: PlaybackSession | null,
): void {
	useEffect(() => {
		const video = videoRef.current;
		if (!video || !session) return;
		const playSessionId = session.playSessionId;
		const reported = new Set<HealthReportKind>();
		let stallTimer: number | null = null;
		let seeking = false;

		const send = (kind: HealthReportKind, detail: string) => {
			if (reported.has(kind)) return;
			reported.add(kind);
			void reportPlaybackProblem({
				playSessionId,
				kind,
				position: Number.isFinite(video.currentTime)
					? video.currentTime
					: null,
				detail,
			});
		};
		const clearStall = () => {
			if (stallTimer !== null) window.clearTimeout(stallTimer);
			stallTimer = null;
		};
		const onWaiting = () => {
			if (video.paused || seeking || stallTimer !== null) return;
			stallTimer = window.setTimeout(() => {
				stallTimer = null;
				if (!video.paused) send("stall", "waited for data");
			}, STALL_REPORT_MS);
		};
		const onSeeking = () => {
			seeking = true;
			clearStall();
		};
		const onSeeked = () => {
			seeking = false;
		};
		const onError = () => {
			const error = video.error;
			if (error && error.code === error.MEDIA_ERR_DECODE)
				send("decode", error.message || "media decode error");
		};
		const onProblem = (event: Event) => {
			const problem = (event as CustomEvent<StreamProblem>).detail;
			if (problem) send(problem.kind, problem.detail);
		};

		video.addEventListener("waiting", onWaiting);
		video.addEventListener("playing", clearStall);
		video.addEventListener("pause", clearStall);
		video.addEventListener("ended", clearStall);
		video.addEventListener("seeking", onSeeking);
		video.addEventListener("seeked", onSeeked);
		video.addEventListener("error", onError);
		video.addEventListener(STREAM_PROBLEM_EVENT, onProblem);
		return () => {
			clearStall();
			video.removeEventListener("waiting", onWaiting);
			video.removeEventListener("playing", clearStall);
			video.removeEventListener("pause", clearStall);
			video.removeEventListener("ended", clearStall);
			video.removeEventListener("seeking", onSeeking);
			video.removeEventListener("seeked", onSeeked);
			video.removeEventListener("error", onError);
			video.removeEventListener(STREAM_PROBLEM_EVENT, onProblem);
		};
	}, [videoRef, session]);
}
