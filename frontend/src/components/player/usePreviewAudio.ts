"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useMusicPlayer } from "./MusicPlayerContext";

// Length Deezer previews run for, used until the clip reports its own duration.
const PREVIEW_SECONDS = 30;

export interface PreviewAudio {
	// Id of the item whose preview is playing, or null.
	playingId: number | null;
	currentTime: number;
	duration: number;
	volume: number;
	setVolume: (volume: number) => void;
	// Starts the preview for an item, or stops it when that item is already playing.
	toggle: (id: number, url: string) => Promise<void>;
	stop: () => void;
}

// Plays the 30 second Deezer previews on the album and track pages. One preview plays at
// a time, and starting one pauses the music bar.
export function usePreviewAudio(initialVolume = 0.7): PreviewAudio {
	const [playingId, setPlayingId] = useState<number | null>(null);
	const [currentTime, setCurrentTime] = useState(0);
	const [duration, setDuration] = useState(0);
	const [volume, setVolumeState] = useState(initialVolume);
	const audioRef = useRef<HTMLAudioElement | null>(null);
	const { pause: pauseMusic } = useMusicPlayer();

	const reset = () => {
		setCurrentTime(0);
		setDuration(0);
	};

	const stop = useCallback(() => {
		audioRef.current?.pause();
		setCurrentTime(0);
		setDuration(0);
		setPlayingId(null);
	}, []);

	const toggle = async (id: number, url: string) => {
		if (playingId === id) {
			stop();
			return;
		}
		audioRef.current?.pause();
		reset();
		pauseMusic();

		// Created without crossOrigin, since the Deezer CDN sends no CORS headers. It is the
		// current preview from here on, so a later toggle or unmount pauses it even while
		// play() is still pending, and events of a replaced preview change nothing.
		const audio = new Audio(url);
		audioRef.current = audio;
		const isCurrent = () => audioRef.current === audio;
		audio.volume = volume;
		audio.addEventListener("timeupdate", () => {
			if (!isCurrent()) return;
			setCurrentTime(audio.currentTime);
			setDuration(audio.duration || PREVIEW_SECONDS);
		});
		audio.addEventListener("loadedmetadata", () => {
			if (isCurrent()) setDuration(audio.duration || PREVIEW_SECONDS);
		});
		audio.addEventListener("ended", () => {
			if (!isCurrent()) return;
			reset();
			setPlayingId(null);
		});
		audio.addEventListener("error", () => {
			if (!isCurrent()) return;
			reset();
			setPlayingId(null);
			console.error("Failed to load audio preview");
		});

		try {
			await audio.play();
			if (!isCurrent()) {
				audio.pause();
				return;
			}
			setPlayingId(id);
		} catch (err) {
			if (!isCurrent()) return;
			console.error("Failed to play preview:", err);
			reset();
			setPlayingId(null);
		}
	};

	const setVolume = (next: number) => {
		setVolumeState(next);
		if (audioRef.current) audioRef.current.volume = next;
	};

	// Unmounting pauses the preview and clears it, so a play() still pending stops at once.
	useEffect(
		() => () => {
			audioRef.current?.pause();
			audioRef.current = null;
		},
		[],
	);

	return {
		playingId,
		currentTime,
		duration,
		volume,
		setVolume,
		toggle,
		stop,
	};
}
