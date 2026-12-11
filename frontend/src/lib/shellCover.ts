"use client";

import { useEffect, useSyncExternalStore } from "react";

// Counts the full-screen routes, such as the player and Watch mode, that cover the app
// navigation. Navigation and the notification bell stop polling while any cover is
// mounted, since nothing they show can be seen.
let coverCount = 0;
const listeners = new Set<() => void>();

function notify() {
	for (const listener of listeners) listener();
}

function subscribe(listener: () => void) {
	listeners.add(listener);
	return () => {
		listeners.delete(listener);
	};
}

const getSnapshot = () => coverCount > 0;
const getServerSnapshot = () => false;

export function addShellCover(): () => void {
	coverCount += 1;
	notify();
	let removed = false;
	return () => {
		if (removed) return;
		removed = true;
		coverCount -= 1;
		notify();
	};
}

// True while a full-screen route hides the app navigation.
export function useShellCovered(): boolean {
	return useSyncExternalStore(subscribe, getSnapshot, getServerSnapshot);
}

// Rendered by a full-screen route layout to mark the app navigation as hidden.
export function ShellCover(): null {
	useEffect(() => addShellCover(), []);
	return null;
}
