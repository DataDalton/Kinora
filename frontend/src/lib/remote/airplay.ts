"use client";

import { useEffect, useState, type RefObject } from "react";

// AirPlay through Safari's own picker on the video element. Other browsers have no such
// picker, so the AirPlay entry only shows where it exists.

type AirPlayVideo = HTMLVideoElement & {
	webkitShowPlaybackTargetPicker?: () => void;
};

interface AvailabilityEvent extends Event {
	availability?: string;
}

export function airPlaySupported(): boolean {
	return (
		typeof window !== "undefined" &&
		"WebKitPlaybackTargetAvailabilityEvent" in window &&
		typeof (HTMLVideoElement.prototype as AirPlayVideo)
			.webkitShowPlaybackTargetPicker === "function"
	);
}

// True while Safari reports an AirPlay receiver on the network for this video.
export function useAirPlayAvailable(
	videoRef: RefObject<HTMLVideoElement | null> | undefined,
): boolean {
	const [available, setAvailable] = useState(false);
	useEffect(() => {
		const video = videoRef?.current;
		if (!video || !airPlaySupported()) return;
		const onChange = (event: Event) =>
			setAvailable(
				(event as AvailabilityEvent).availability === "available",
			);
		video.addEventListener(
			"webkitplaybacktargetavailabilitychanged",
			onChange,
		);
		return () =>
			video.removeEventListener(
				"webkitplaybacktargetavailabilitychanged",
				onChange,
			);
	}, [videoRef]);
	return available;
}

export function showAirPlayPicker(video: HTMLVideoElement | null): boolean {
	const target = video as AirPlayVideo | null;
	if (!target?.webkitShowPlaybackTargetPicker) return false;
	target.webkitShowPlaybackTargetPicker();
	return true;
}
