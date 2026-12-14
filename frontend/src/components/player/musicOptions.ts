"use client";

import { createContext, useContext } from "react";
import {
	DEFAULT_MUSIC_SETTINGS,
	type RepeatMode,
} from "@/lib/api/playerSettings";
import type { SleepTimer } from "@/lib/playback/sleepTimer";

// Repeat, shuffle, crossfade, speed and the sleep timer of the music player. Repeat, shuffle
// and crossfade are the profile's and saved there. Speed and the sleep timer last for this tab.
// The context lives apart from the player so pages that replace the player still read it.
export interface MusicOptionsValue {
	repeat: RepeatMode;
	shuffle: boolean;
	crossfadeSeconds: number;
	rate: number;
	sleepTimer: SleepTimer | null;
	// Seconds until the sleep timer pauses, or null while it is off or waits for the track end.
	sleepSecondsLeft: number | null;
	setRepeat: (repeat: RepeatMode) => void;
	setShuffle: (shuffle: boolean) => void;
	setCrossfadeSeconds: (seconds: number) => void;
	setRate: (rate: number) => void;
	chooseSleepMinutes: (minutes: number | null) => void;
	chooseSleepAtTrackEnd: () => void;
	// The message of a failed save, or null.
	saveError: string | null;
}

const noop = () => {};

// Outside the music player, such as in tests, the options do nothing.
const inactiveOptions: MusicOptionsValue = {
	...DEFAULT_MUSIC_SETTINGS,
	rate: 1,
	sleepTimer: null,
	sleepSecondsLeft: null,
	setRepeat: noop,
	setShuffle: noop,
	setCrossfadeSeconds: noop,
	setRate: noop,
	chooseSleepMinutes: noop,
	chooseSleepAtTrackEnd: noop,
	saveError: null,
};

export const MusicOptionsContext =
	createContext<MusicOptionsValue>(inactiveOptions);

export function useMusicOptions(): MusicOptionsValue {
	return useContext(MusicOptionsContext);
}
