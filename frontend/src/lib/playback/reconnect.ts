import axios from "axios";

// Waits before each attempt to open a stream again after it dropped. The last one repeats.
export const RECONNECT_DELAYS_MS = [1000, 2000, 4000, 8000, 15_000];
// How long a player keeps trying while the server can't be reached.
export const RECONNECT_GIVE_UP_MS = 5 * 60_000;
// Attempts while the server answers but the stream keeps failing.
export const RECONNECT_ANSWERED_ATTEMPTS = 4;
// A stream that played this long after a reconnect starts the counts again when it drops.
export const RECONNECT_HEALTHY_MS = 30_000;

export const RECONNECTING_MESSAGE = "Connection lost. Reconnecting";
export const UNREACHABLE_MESSAGE =
	"The server can't be reached. Check that it is running and that this device is connected to the network.";

// True when no answer came, or a proxy answered that the server behind it is down.
export function isServerUnreachable(error: unknown): boolean {
	if (!axios.isAxiosError(error)) return false;
	const status = error.response?.status;
	return (
		status === undefined ||
		status === 502 ||
		status === 504 ||
		(status === 503 &&
			typeof (error.response?.data as { detail?: unknown } | undefined)
				?.detail !== "string")
	);
}

// True when the server failed at the request itself, as it may while it still starts up.
export function isServerFailure(error: unknown): boolean {
	return axios.isAxiosError(error) && (error.response?.status ?? 0) >= 500;
}

// Times the attempts to open a dropped stream again. An attempt also runs as soon as the
// browser reports that the network is back.
export class StreamReconnect {
	private timer: number | null = null;
	private attempts = 0;
	// Failures the server answered. The ones while it was unreachable don't count here, since a
	// server that starts up again can fail a few requests first.
	private answeredFailures = 0;
	private failingSince: number | null = null;
	private openedAt: number | null = null;

	constructor(private readonly attempt: () => void) {}

	// Whether the stream dropped and has not played well since.
	get failing(): boolean {
		return this.failingSince !== null;
	}

	// Plans the next attempt. False once the player should show the error instead.
	schedule(serverAnswered: boolean): boolean {
		const now = Date.now();
		if (
			this.openedAt !== null &&
			now - this.openedAt >= RECONNECT_HEALTHY_MS
		)
			this.reset();
		this.openedAt = null;
		this.failingSince ??= now;
		if (serverAnswered) this.answeredFailures += 1;
		if (
			serverAnswered
				? this.answeredFailures > RECONNECT_ANSWERED_ATTEMPTS
				: now - this.failingSince >= RECONNECT_GIVE_UP_MS
		) {
			this.cancel();
			return false;
		}
		this.clearTimer();
		const delay =
			RECONNECT_DELAYS_MS[
				Math.min(this.attempts, RECONNECT_DELAYS_MS.length - 1)
			];
		this.timer = window.setTimeout(this.run, delay);
		window.addEventListener("online", this.run);
		return true;
	}

	// The stream is open again.
	opened(): void {
		this.clearTimer();
		this.openedAt = Date.now();
	}

	// Drops a planned attempt and starts the counts again.
	cancel(): void {
		this.clearTimer();
		this.reset();
	}

	private run = () => {
		this.clearTimer();
		this.attempts += 1;
		this.attempt();
	};

	private clearTimer(): void {
		if (this.timer !== null) window.clearTimeout(this.timer);
		this.timer = null;
		window.removeEventListener("online", this.run);
	}

	private reset(): void {
		this.attempts = 0;
		this.answeredFailures = 0;
		this.failingSince = null;
		this.openedAt = null;
	}
}
