"use client";

import { useEffect, useState, type RefObject } from "react";
import {
	ambientBackground,
	edgeColors,
	SAMPLE_HEIGHT,
	SAMPLE_INTERVAL_MS,
	SAMPLE_WIDTH,
} from "@/lib/playback/ambient";

// The CSS background of the ambient light around the video, or null while it is off, the
// video shows no picture, or the browser refuses to read it.
export function useAmbientLight(
	videoRef: RefObject<HTMLVideoElement | null>,
	enabled: boolean,
	playing: boolean,
): string | null {
	const [background, setBackground] = useState<string | null>(null);

	useEffect(() => {
		const video = videoRef.current;
		if (!enabled || !video) return;
		const canvas = document.createElement("canvas");
		canvas.width = SAMPLE_WIDTH;
		canvas.height = SAMPLE_HEIGHT;
		const context = canvas.getContext("2d", { willReadFrequently: true });
		if (!context) return;
		let stopped = false;
		const sample = () => {
			if (stopped || video.readyState < 2 || video.videoWidth === 0)
				return;
			try {
				context.drawImage(video, 0, 0, SAMPLE_WIDTH, SAMPLE_HEIGHT);
				const pixels = context.getImageData(
					0,
					0,
					SAMPLE_WIDTH,
					SAMPLE_HEIGHT,
				).data;
				setBackground(
					ambientBackground(
						edgeColors(pixels, SAMPLE_WIDTH, SAMPLE_HEIGHT),
					),
				);
			} catch {
				// A picture from another origin can't be read, so the light stays off.
				stopped = true;
				setBackground(null);
			}
		};
		sample();
		const interval = playing
			? window.setInterval(sample, SAMPLE_INTERVAL_MS)
			: null;
		video.addEventListener("seeked", sample);
		video.addEventListener("loadeddata", sample);
		return () => {
			stopped = true;
			if (interval !== null) window.clearInterval(interval);
			video.removeEventListener("seeked", sample);
			video.removeEventListener("loadeddata", sample);
		};
	}, [videoRef, enabled, playing]);

	return enabled ? background : null;
}
