// The sleep timer of the video player. It ends playback after a set time or at the end of the
// item playing, fading the volume out over SLEEP_FADE_SECONDS before it pauses.

// Seconds the volume takes to fade to silence before playback pauses.
export const SLEEP_FADE_SECONDS = 20;
// The choices of the sleep timer menu, in minutes.
export const SLEEP_MINUTES = [15, 30, 45, 60, 90, 120];

export type SleepTimer =
	// Ends at a wall clock time in milliseconds since the epoch.
	| { kind: "minutes"; minutes: number; endsAt: number }
	// Ends with the item playing, at the start of its credits or at its end.
	| { kind: "item" };

export interface SleepState {
	// Share of the chosen volume that plays now, from 1 down to 0.
	volumeFactor: number;
	// True once the timer has run out and playback should pause.
	done: boolean;
	// Seconds until playback pauses, or null while unknown.
	secondsLeft: number | null;
}

const IDLE: SleepState = { volumeFactor: 1, done: false, secondsLeft: null };

export function startMinutes(minutes: number, now: number): SleepTimer {
	return { kind: "minutes", minutes, endsAt: now + minutes * 60_000 };
}

// The volume share and remaining time of a timer. position and endPosition are seconds of the
// item, endPosition null while the duration is unknown.
export function sleepState(
	timer: SleepTimer | null,
	now: number,
	position: number,
	endPosition: number | null,
): SleepState {
	if (!timer) return IDLE;
	let secondsLeft: number | null;
	if (timer.kind === "minutes") {
		secondsLeft = (timer.endsAt - now) / 1000;
	} else {
		if (endPosition === null || !(endPosition > 0)) return IDLE;
		secondsLeft = endPosition - position;
	}
	if (secondsLeft <= 0)
		return { volumeFactor: 0, done: true, secondsLeft: 0 };
	const volumeFactor = Math.min(1, secondsLeft / SLEEP_FADE_SECONDS);
	return { volumeFactor, done: false, secondsLeft };
}

// "12 min left" or "40 s left" for the remaining time of a timer.
export function sleepLabel(secondsLeft: number | null): string | null {
	if (secondsLeft === null) return null;
	if (secondsLeft >= 60) return `${Math.ceil(secondsLeft / 60)} min left`;
	return `${Math.max(0, Math.ceil(secondsLeft))} s left`;
}
