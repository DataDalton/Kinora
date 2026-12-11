"use client";

import { useSyncExternalStore } from "react";
import { createLocalStorageStore } from "../localStorageStore";

export interface VolumeSetting {
	volume: number;
	muted: boolean;
}

const DEFAULT_VOLUME: VolumeSetting = { volume: 1, muted: false };

function parseVolume(raw: string | null): VolumeSetting {
	if (!raw) return DEFAULT_VOLUME;
	try {
		const parsed = JSON.parse(raw) as Partial<VolumeSetting>;
		const volume =
			typeof parsed.volume === "number" &&
			parsed.volume >= 0 &&
			parsed.volume <= 1
				? parsed.volume
				: DEFAULT_VOLUME.volume;
		return { volume, muted: parsed.muted === true };
	} catch {
		return DEFAULT_VOLUME;
	}
}

// Volume and mute shared by the video player and the music bar, kept across visits.
export const volumeStore = createLocalStorageStore<VolumeSetting>({
	key: "playerVolume",
	serverValue: DEFAULT_VOLUME,
	parse: parseVolume,
	serialize: (value) => JSON.stringify(value),
});

export function useVolumeSetting(): VolumeSetting {
	return useSyncExternalStore(
		volumeStore.subscribe,
		volumeStore.getSnapshot,
		volumeStore.getServerSnapshot,
	);
}
