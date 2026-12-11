import { describe, expect, it } from "vitest";
import {
	correctionFor,
	DRIFT_TOLERANCE_SECONDS,
	expectedPosition,
	ServerClock,
	SEEK_THRESHOLD_SECONDS,
	type PartyState,
} from "@/lib/party/sync";

// A player whose clock runs at its own offset from the server, playing at the rate the sync
// sets. Time moves in fixed steps, the player decodes a little slower than real time, and
// the sync runs at its own interval, like the real one.
function simulate({
	startDrift,
	clockOffset,
	decodeSpeed = 0.997,
	seconds = 30,
}: {
	startDrift: number;
	clockOffset: number;
	decodeSpeed?: number;
	seconds?: number;
}) {
	const state: PartyState = {
		paused: false,
		position: 100,
		rate: 1,
		at: 5000,
		seq: 1,
		by: 1,
	};
	const clock = new ServerClock();
	let serverTime = 5000;
	const localTime = () => serverTime - clockOffset;
	// Round trips with uneven halves. The shortest one carries the least error.
	for (const [up, down] of [
		[0.04, 0.01],
		[0.012, 0.011],
		[0.2, 0.03],
		[0.02, 0.09],
	]) {
		const sentAt = localTime();
		serverTime += up;
		const stamped = serverTime;
		serverTime += down;
		clock.addSample(sentAt, stamped, localTime());
	}
	let position = expectedPosition(state, serverTime) + startDrift;
	let rate = 1;
	let seeks = 0;
	const step = 0.05;
	const syncEvery = 0.5;
	let sinceSync = 0;
	const drifts: Array<{ at: number; drift: number }> = [];
	for (let elapsed = 0; elapsed < seconds; elapsed += step) {
		serverTime += step;
		position += step * rate * decodeSpeed;
		sinceSync += step;
		if (sinceSync >= syncEvery) {
			sinceSync = 0;
			const expected = expectedPosition(
				state,
				clock.serverNow(localTime()),
			);
			const correction = correctionFor(position, expected, state);
			if (correction.action === "seek") {
				position = correction.position;
				seeks += 1;
			}
			rate = correction.rate;
		}
		drifts.push({
			at: elapsed,
			drift: position - expectedPosition(state, serverTime),
		});
	}
	return { drifts, seeks, clock, finalRate: rate };
}

describe("party sync", () => {
	it("estimates the server clock from the round trip with the least delay", () => {
		const { clock } = simulate({ startDrift: 0, clockOffset: 3.7 });
		expect(Math.abs(clock.offset() - 3.7)).toBeLessThan(0.002);
	});

	it("closes a small drift with rate changes and no seek", () => {
		const { drifts, seeks } = simulate({
			startDrift: -0.6,
			clockOffset: -42.25,
		});
		expect(seeks).toBe(0);
		const settled = drifts.filter((sample) => sample.at > 15);
		for (const sample of settled) {
			expect(Math.abs(sample.drift)).toBeLessThanOrEqual(
				DRIFT_TOLERANCE_SECONDS + 0.02,
			);
		}
	});

	it("catches up from ahead as well as from behind", () => {
		const { drifts, seeks } = simulate({
			startDrift: 0.7,
			clockOffset: 1.5,
		});
		expect(seeks).toBe(0);
		expect(Math.abs(drifts[drifts.length - 1].drift)).toBeLessThanOrEqual(
			DRIFT_TOLERANCE_SECONDS + 0.02,
		);
	});

	it("seeks once past the threshold and then holds", () => {
		const { drifts, seeks } = simulate({
			startDrift: -5,
			clockOffset: 0.3,
		});
		expect(seeks).toBe(1);
		const afterSeek = drifts.filter((sample) => sample.at > 1);
		for (const sample of afterSeek) {
			expect(Math.abs(sample.drift)).toBeLessThan(SEEK_THRESHOLD_SECONDS);
		}
		expect(Math.abs(drifts[drifts.length - 1].drift)).toBeLessThanOrEqual(
			DRIFT_TOLERANCE_SECONDS + 0.02,
		);
	});

	it("never moves the rate more than a few percent", () => {
		const correction = correctionFor(100.9, 100, {
			paused: false,
			rate: 1,
		});
		expect(correction.action).toBe("rate");
		expect(correction.rate).toBeGreaterThanOrEqual(0.95);
		expect(correction.rate).toBeLessThan(1);
		const behind = correctionFor(99.1, 100, { paused: false, rate: 2 });
		expect(behind.rate).toBeLessThanOrEqual(2 * 1.05);
		expect(behind.rate).toBeGreaterThan(2);
	});

	it("holds a paused player at the party position", () => {
		const state: PartyState = {
			paused: true,
			position: 42,
			rate: 1,
			at: 10,
			seq: 3,
			by: 1,
		};
		expect(expectedPosition(state, 99)).toBe(42);
		expect(correctionFor(42.2, 42, state).action).toBe("none");
		expect(correctionFor(43, 42, state)).toMatchObject({
			action: "seek",
			position: 42,
		});
	});

	it("starts a late joiner at the current position", () => {
		const state: PartyState = {
			paused: false,
			position: 600,
			rate: 1,
			at: 1000,
			seq: 9,
			by: 1,
		};
		const clock = new ServerClock();
		clock.seed(1000, 400);
		expect(expectedPosition(state, clock.serverNow(430))).toBeCloseTo(630);
	});
});
