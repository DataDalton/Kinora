import { describe, expect, test } from "vitest";
import {
	createDynamicsState,
	curveReductionDb,
	gainOfDb,
	processDynamics,
	smoothing,
} from "../../public/worklets/kinoraDynamics.js";
import {
	limiterDynamics,
	NEUTRAL_DYNAMICS,
	nightDynamics,
	type DynamicsSettings,
} from "@/lib/playback/audioProcessing";

const SAMPLE_RATE = 48_000;
const BLOCK = 128;

// Runs whole channels through the processor one render block at a time, as the browser does.
function run(
	channels: Float32Array[],
	settings: DynamicsSettings,
	outputChannels = channels.length,
): Float32Array[] {
	const frames = channels[0].length;
	const output = Array.from(
		{ length: outputChannels },
		() => new Float32Array(frames),
	);
	const state = createDynamicsState();
	for (let start = 0; start < frames; start += BLOCK) {
		const end = Math.min(start + BLOCK, frames);
		const input = channels.map((channel) => channel.subarray(start, end));
		const block = output.map((channel) => channel.subarray(start, end));
		processDynamics(input, block, settings, state, SAMPLE_RATE);
	}
	return output;
}

function levelDb(sample: number): number {
	return 20 * Math.log10(Math.abs(sample));
}

// A seeded random source, so the loud signal is the same on every run.
function random(seed: number) {
	let value = seed;
	return () => {
		value = (value * 1664525 + 1013904223) % 4294967296;
		return value / 4294967296;
	};
}

describe("compressor curve", () => {
	test("leaves levels under the knee alone and lowers those over it by the ratio", () => {
		expect(curveReductionDb(-40, -24, 3, 6)).toBe(0);
		expect(curveReductionDb(-6, -24, 3, 6)).toBeCloseTo(
			(1 / 3 - 1) * 18,
			9,
		);
		expect(curveReductionDb(-6, -24, 1, 6)).toBe(0);
	});

	test("the knee meets both straight parts", () => {
		const threshold = -24;
		const ratio = 3;
		const knee = 6;
		const top = curveReductionDb(
			threshold + knee / 2,
			threshold,
			ratio,
			knee,
		);
		expect(top).toBeCloseTo((1 / ratio - 1) * (knee / 2), 9);
		expect(
			curveReductionDb(threshold - knee / 2, threshold, ratio, knee),
		).toBeCloseTo(0, 9);
		// Inside the knee the reduction is under the hard curve.
		expect(
			curveReductionDb(threshold, threshold, ratio, knee),
		).toBeLessThan(0);
	});

	test("smoothing keeps less of the old value for shorter times", () => {
		expect(smoothing(0, SAMPLE_RATE)).toBe(0);
		expect(smoothing(0.01, SAMPLE_RATE)).toBeLessThan(
			smoothing(0.25, SAMPLE_RATE),
		);
	});
});

describe("linked dynamics", () => {
	test("night mode settles at the curve plus the contract's makeup", () => {
		const settings = nightDynamics("strong");
		const level = gainOfDb(-10);
		const frames = SAMPLE_RATE * 2;
		const input = [new Float32Array(frames).fill(level)];
		const [output] = run(input, settings);
		const expected =
			-10 +
			curveReductionDb(
				-10,
				settings.threshold,
				settings.ratio,
				settings.knee,
			) +
			settings.makeupDb;
		expect(levelDb(output[frames - 1])).toBeCloseTo(expected, 2);
	});

	test("one gain applies to every channel, so the image holds", () => {
		const frames = SAMPLE_RATE / 2;
		const loud = new Float32Array(frames);
		const quiet = new Float32Array(frames);
		const center = new Float32Array(frames);
		for (let frame = 0; frame < frames; frame++) {
			const wave = Math.sin((2 * Math.PI * 440 * frame) / SAMPLE_RATE);
			loud[frame] = 0.9 * wave;
			quiet[frame] = 0.05 * wave;
			center[frame] = 0.3 * wave;
		}
		const output = run([loud, quiet, center], nightDynamics("strong"));
		for (let frame = 1; frame < frames; frame += 97) {
			if (Math.abs(loud[frame]) < 1e-3) continue;
			const gain = output[0][frame] / loud[frame];
			expect(output[1][frame]).toBeCloseTo(quiet[frame] * gain, 6);
			expect(output[2][frame]).toBeCloseTo(center[frame] * gain, 6);
		}
	});

	test("the limiter holds every sample at or under -1 dBFS", () => {
		const settings = limiterDynamics(true);
		const ceiling = gainOfDb(-1);
		const next = random(7);
		const frames = SAMPLE_RATE;
		const channels = Array.from({ length: 6 }, () => {
			const channel = new Float32Array(frames);
			for (let frame = 0; frame < frames; frame++)
				// Bursts up to +6 dBFS with sudden jumps between them.
				channel[frame] =
					(next() * 2 - 1) * (frame % 4800 < 2400 ? 2 : 0.3);
			return channel;
		});
		const output = run(channels, settings);
		let peak = 0;
		for (const channel of output)
			for (const sample of channel)
				peak = Math.max(peak, Math.abs(sample));
		expect(peak).toBeLessThanOrEqual(ceiling);
		expect(peak).toBeGreaterThan(ceiling * 0.9);
	});

	test("the limiter leaves quiet sound alone", () => {
		const frames = SAMPLE_RATE / 4;
		const input = new Float32Array(frames);
		for (let frame = 0; frame < frames; frame++)
			input[frame] =
				0.1 * Math.sin((2 * Math.PI * 1000 * frame) / SAMPLE_RATE);
		const [output] = run([input], limiterDynamics(true));
		for (let frame = 0; frame < frames; frame += 113)
			expect(output[frame]).toBeCloseTo(input[frame], 6);
	});

	test("neutral settings copy the input and silence extra output channels", () => {
		const input = [
			Float32Array.from({ length: BLOCK }, (_, index) => index / BLOCK),
		];
		const output = run(input, NEUTRAL_DYNAMICS, 2);
		expect(Array.from(output[0])).toEqual(Array.from(input[0]));
		expect(output[1].every((sample) => sample === 0)).toBe(true);
	});
});
