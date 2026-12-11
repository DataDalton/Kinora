// Playback sync for watch parties. Pure functions and a clock estimator, so the behaviour is
// tested with simulated clocks.
//
// The server keeps the party state as a position at a server time. Each player estimates the
// offset between its own clock and the server's from round trips over the socket, and from
// that computes where the party is right now. A player that drifts a little changes its
// playback rate slightly until it catches up, and only a drift past SEEK_THRESHOLD_SECONDS
// makes it seek, since a seek stalls the picture while a small rate change is not noticed.

export interface PartyState {
	paused: boolean;
	position: number;
	rate: number;
	// Server time of position, in epoch seconds.
	at: number;
	seq: number;
	by: number | null;
}

// A drift at or below this plays on at the party's rate.
export const DRIFT_TOLERANCE_SECONDS = 0.08;
// A drift past this seeks instead of changing the rate.
export const SEEK_THRESHOLD_SECONDS = 1.0;
// A paused player seeks once it is this far from the party's position.
export const PAUSED_SEEK_SECONDS = 0.35;
// The largest share the rate moves away from the party's rate while catching up.
export const MAX_RATE_ADJUSTMENT = 0.05;
// A drift is closed over about this many seconds of playback.
export const CATCH_UP_SECONDS = 3;
// Round trips kept by the clock estimator.
export const CLOCK_SAMPLES = 12;

export function clamp(value: number, low: number, high: number): number {
	return Math.min(high, Math.max(low, value));
}

// Where the party is at the given server time.
export function expectedPosition(state: PartyState, serverNow: number): number {
	if (state.paused) return state.position;
	const elapsed = Math.max(0, serverNow - state.at);
	return state.position + elapsed * state.rate;
}

export type Correction =
	| { action: "none"; rate: number; drift: number }
	| { action: "rate"; rate: number; drift: number }
	| { action: "seek"; position: number; rate: number; drift: number };

// What a following player does about the gap between its position and the party's.
// drift is positive when the player is ahead.
export function correctionFor(
	localPosition: number,
	expected: number,
	state: Pick<PartyState, "paused" | "rate">,
): Correction {
	const drift = localPosition - expected;
	const rate = state.rate;
	if (state.paused) {
		return Math.abs(drift) > PAUSED_SEEK_SECONDS
			? { action: "seek", position: expected, rate, drift }
			: { action: "none", rate, drift };
	}
	if (Math.abs(drift) >= SEEK_THRESHOLD_SECONDS) {
		return { action: "seek", position: expected, rate, drift };
	}
	if (Math.abs(drift) <= DRIFT_TOLERANCE_SECONDS) {
		return { action: "none", rate, drift };
	}
	const adjustment = clamp(
		drift / CATCH_UP_SECONDS,
		-MAX_RATE_ADJUSTMENT,
		MAX_RATE_ADJUSTMENT,
	);
	return { action: "rate", rate: rate * (1 - adjustment), drift };
}

interface ClockSample {
	offset: number;
	roundTrip: number;
}

// Estimates serverTime - localTime, in seconds, NTP style. Each sample takes the local time
// a request left, the server time in the answer and the local time the answer came back, and
// assumes the answer was stamped halfway through the round trip. Of the recent samples the
// one with the shortest round trip wins, since queueing delays make the halves uneven.
export class ServerClock {
	private samples: ClockSample[] = [];
	private seeded: number | null = null;

	addSample(sentAt: number, serverTime: number, receivedAt: number): void {
		if (receivedAt < sentAt) return;
		const roundTrip = receivedAt - sentAt;
		const offset = serverTime - (sentAt + receivedAt) / 2;
		this.samples.push({ offset, roundTrip });
		if (this.samples.length > CLOCK_SAMPLES) this.samples.shift();
	}

	// An offset from a one-way message, used until the first round trip completes.
	seed(serverTime: number, receivedAt: number): void {
		this.seeded = serverTime - receivedAt;
	}

	hasSamples(): boolean {
		return this.samples.length > 0;
	}

	offset(): number {
		if (this.samples.length === 0) return this.seeded ?? 0;
		let best = this.samples[0];
		for (const sample of this.samples) {
			if (sample.roundTrip < best.roundTrip) best = sample;
		}
		return best.offset;
	}

	// The server time at the given local time, both in seconds.
	serverNow(localNow: number): number {
		return localNow + this.offset();
	}
}
