"use client";

import { useEffect, type RefObject } from "react";
import type { PlaybackSession } from "@/lib/api/playback";

// Seconds the lock screen's skip buttons move by default.
const DEFAULT_SKIP_SECONDS = 10;

function mediaSessionOf(): MediaSession | undefined {
	return typeof navigator !== "undefined"
		? navigator.mediaSession
		: undefined;
}

// Lock screen, headset, media key and notification controls for a video, so listen mode plays on
// with the screen off like music and a watch party hears about each press. Only active while
// enabled.
export function useVideoMediaSession({
	videoRef,
	session,
	enabled,
	playing,
	currentTime,
	duration,
	onViewerAction,
	onNext,
}: {
	videoRef: RefObject<HTMLVideoElement | null>;
	session: PlaybackSession | null;
	enabled: boolean;
	playing: boolean;
	currentTime: number;
	duration: number;
	// Called before a press is carried out.
	onViewerAction: () => void;
	// Plays the next item, or null when nothing follows.
	onNext: (() => void) | null;
}) {
	const media = session?.media ?? null;
	useEffect(() => {
		const mediaSession = mediaSessionOf();
		if (!mediaSession || !enabled || !media) return;
		if (typeof MediaMetadata !== "undefined") {
			const artwork = media.posterUrl ?? media.backdropUrl;
			mediaSession.metadata = new MediaMetadata({
				title: media.title,
				artist: media.subtitle ?? "",
				album: "",
				artwork: artwork ? [{ src: artwork, sizes: "500x750" }] : [],
			});
		}
		const handlers: Array<
			[MediaSessionAction, MediaSessionActionHandler | null]
		> = [
			["play", () => void videoRef.current?.play().catch(() => {})],
			["pause", () => videoRef.current?.pause()],
			[
				"seekbackward",
				(details) => {
					const video = videoRef.current;
					if (video)
						video.currentTime = Math.max(
							0,
							video.currentTime -
								(details.seekOffset ?? DEFAULT_SKIP_SECONDS),
						);
				},
			],
			[
				"seekforward",
				(details) => {
					const video = videoRef.current;
					if (video)
						video.currentTime +=
							details.seekOffset ?? DEFAULT_SKIP_SECONDS;
				},
			],
			[
				"seekto",
				(details) => {
					const video = videoRef.current;
					if (video && details.seekTime !== undefined)
						video.currentTime = details.seekTime;
				},
			],
			["nexttrack", onNext ? () => onNext() : null],
		];
		for (const [action, handler] of handlers) {
			const press: MediaSessionActionHandler | null = handler
				? (details) => {
						onViewerAction();
						handler(details);
					}
				: null;
			try {
				mediaSession.setActionHandler(action, press);
			} catch {
				// Browsers throw for actions they do not support.
			}
		}
		return () => {
			for (const [action] of handlers) {
				try {
					mediaSession.setActionHandler(action, null);
				} catch {
					// Same as above.
				}
			}
			mediaSession.metadata = null;
		};
	}, [videoRef, enabled, media, onViewerAction, onNext]);

	useEffect(() => {
		const mediaSession = mediaSessionOf();
		if (!mediaSession || !enabled) return;
		mediaSession.playbackState = playing ? "playing" : "paused";
		if (duration > 0 && mediaSession.setPositionState) {
			try {
				mediaSession.setPositionState({
					duration,
					position: Math.min(currentTime, duration),
					playbackRate: 1,
				});
			} catch {
				// Rejects positions past the end while the duration settles.
			}
		}
	}, [enabled, playing, currentTime, duration]);
}
