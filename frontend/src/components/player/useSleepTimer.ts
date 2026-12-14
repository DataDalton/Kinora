"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
	sleepState,
	startMinutes,
	type SleepState,
	type SleepTimer,
} from "@/lib/playback/sleepTimer";

// Milliseconds between two checks of a timer set in minutes.
const TICK_MS = 500;

interface SleepTimerOptions {
	// Seconds into the item, for a timer that ends with it.
	position: number;
	// Where the item ends for the timer, its credits or its end, null while unknown.
	endPosition: number | null;
	// Pauses playback once the timer runs out.
	onDone: () => void;
}

// The video player's sleep timer. Its volume factor lowers the volume over the last seconds,
// and when it runs out playback pauses and the timer clears.
export function useSleepTimer({
	position,
	endPosition,
	onDone,
}: SleepTimerOptions) {
	const [timer, setTimer] = useState<SleepTimer | null>(null);
	// The clock is read only once a timer in minutes is chosen, so the first render, which the
	// build also runs ahead of time, reads no clock.
	const [now, setNow] = useState(0);

	useEffect(() => {
		if (timer?.kind !== "minutes") return;
		const interval = window.setInterval(() => setNow(Date.now()), TICK_MS);
		return () => window.clearInterval(interval);
	}, [timer]);

	const state: SleepState = sleepState(timer, now, position, endPosition);
	// A timer that ran out clears while rendering, and the count of runs tells the effect below
	// to pause playback once.
	const [runOuts, setRunOuts] = useState(0);
	if (state.done && timer !== null) {
		setTimer(null);
		setRunOuts(runOuts + 1);
	}

	const doneRef = useRef(onDone);
	useEffect(() => {
		doneRef.current = onDone;
	});
	useEffect(() => {
		if (runOuts > 0) doneRef.current();
	}, [runOuts]);

	const chooseMinutes = useCallback((minutes: number | null) => {
		const at = Date.now();
		setNow(at);
		setTimer(minutes === null ? null : startMinutes(minutes, at));
	}, []);
	const chooseItemEnd = useCallback(() => setTimer({ kind: "item" }), []);

	return { timer, state, chooseMinutes, chooseItemEnd };
}
