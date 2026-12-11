"use client";

import {
	createContext,
	useContext,
	useEffect,
	useLayoutEffect,
	useRef,
	type ReactNode,
} from "react";
import type { PresenceSource, RemotePresence } from "./presence";
import type { RemoteCommand, RemoteState } from "./types";

export interface RemotePresenceValue {
	presence: RemotePresence;
	// Opens a page in this tab, used to start an item a command asked for.
	navigate: (path: string) => void;
}

const RemotePresenceContext = createContext<RemotePresenceValue | null>(null);

export function RemotePresenceProvider({
	value,
	children,
}: {
	value: RemotePresenceValue | null;
	children: ReactNode;
}) {
	return (
		<RemotePresenceContext.Provider value={value}>
			{children}
		</RemotePresenceContext.Provider>
	);
}

// Null outside the realtime provider, such as in tests, where nothing registers.
export function useRemotePresence(): RemotePresenceValue | null {
	return useContext(RemotePresenceContext);
}

// Priorities of the parts of a page that claim the device. The highest one present answers.
export const SOURCE_PRIORITY = { watch: 1, music: 2, video: 3 } as const;

// Registers this tab as a device while active, reporting state and passing commands to
// onCommand. state and onCommand may change on every render.
export function useRemoteSource(
	active: boolean,
	priority: number,
	state: RemoteState,
	onCommand: (command: RemoteCommand) => void,
): void {
	const remote = useRemotePresence();
	const presence = remote?.presence ?? null;
	const stateRef = useRef(state);
	const commandRef = useRef(onCommand);
	const sourceRef = useRef<PresenceSource | null>(null);

	// Updated during commit, so a command arriving right after a render already reaches the
	// handler and state from that render.
	useLayoutEffect(() => {
		stateRef.current = state;
		commandRef.current = onCommand;
		if (presence && sourceRef.current) presence.notify(sourceRef.current);
	});

	useEffect(() => {
		if (!presence || !active) return;
		const source: PresenceSource = {
			priority,
			getState: () => stateRef.current,
			onCommand: (command) => commandRef.current(command),
		};
		sourceRef.current = source;
		const release = presence.claim(source);
		return () => {
			sourceRef.current = null;
			release();
		};
	}, [presence, active, priority]);
}
