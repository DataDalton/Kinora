// Stops of play sessions that an administrator ended from the dashboard. The realtime
// socket passes each playback_stopped message here, and the session reporter of that
// play session pauses the media and shows the reason.

type StopHandler = (reason: string) => void;

const handlers = new Map<string, Set<StopHandler>>();

// Runs handler when the given play session is stopped. Returns the unsubscribe function.
export function onSessionStopped(
	playSessionId: string,
	handler: StopHandler,
): () => void {
	let set = handlers.get(playSessionId);
	if (!set) {
		set = new Set();
		handlers.set(playSessionId, set);
	}
	set.add(handler);
	return () => {
		const current = handlers.get(playSessionId);
		if (!current) return;
		current.delete(handler);
		if (current.size === 0) handlers.delete(playSessionId);
	};
}

// Delivers a stop to the handlers of that play session. Returns how many ran.
export function notifySessionStopped(
	playSessionId: string,
	reason: string,
): number {
	const set = handlers.get(playSessionId);
	if (!set) return 0;
	let count = 0;
	for (const handler of Array.from(set)) {
		try {
			handler(reason);
			count += 1;
		} catch {
			// One failing handler must not block the others.
		}
	}
	return count;
}
