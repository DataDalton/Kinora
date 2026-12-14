// Linked dynamics for the video player's audio chain, loaded as an AudioWorklet module from
// the app's own origin. One gain reduction follows the loudest channel of each sample and
// applies to every channel alike, so a compressed or limited mix keeps its image on any
// number of channels. The functions are exported so the same code runs in the unit tests.
//
// Settings: threshold, knee and makeupDb in dB, ratio as N to 1, attack and release in
// seconds, and ceilingDb, a level no output sample passes, or null for none.

export const PROCESSOR_NAME = "kinora-dynamics";

// Level of digital silence in dB, below any threshold.
const SILENCE_DB = -200;

// Share of the ceiling a sample is held to, a little under it, so rounding the sample to a
// 32 bit float can never lift it over the ceiling.
const CEILING_MARGIN = 1 - 2 ** -22;

export function gainOfDb(db) {
	return Math.pow(10, db / 20);
}

// The gain change in dB the compressor curve asks for at a level, zero or below. The knee
// rounds the corner over its width, centered on the threshold.
export function curveReductionDb(levelDb, threshold, ratio, knee) {
	if (!(ratio > 1)) return 0;
	const over = levelDb - threshold;
	const slope = 1 / ratio - 1;
	if (knee > 0 && Math.abs(over) <= knee / 2) {
		const into = over + knee / 2;
		return (slope * into * into) / (2 * knee);
	}
	return over > 0 ? slope * over : 0;
}

// The share of the previous value a one pole smoother keeps per sample.
export function smoothing(seconds, sampleRate) {
	return seconds > 0 && sampleRate > 0
		? Math.exp(-1 / (seconds * sampleRate))
		: 0;
}

export function createDynamicsState() {
	return { reductionDb: 0 };
}

function isNeutral(settings) {
	return (
		!(settings.ratio > 1) &&
		!settings.makeupDb &&
		(settings.ceilingDb === null || settings.ceilingDb === undefined)
	);
}

// Processes one block. input and output hold one Float32Array per channel. Channels the
// output has beyond the input are filled with silence. Answers the state after the block.
export function processDynamics(input, output, settings, state, sampleRate) {
	const channels = Math.min(input.length, output.length);
	const frames = output.length > 0 ? output[0].length : 0;
	for (let channel = channels; channel < output.length; channel++)
		output[channel].fill(0);
	if (channels === 0) return state;
	if (isNeutral(settings)) {
		for (let channel = 0; channel < channels; channel++)
			output[channel].set(input[channel].subarray(0, frames));
		state.reductionDb = 0;
		return state;
	}
	const attack = smoothing(settings.attack, sampleRate);
	const release = smoothing(settings.release, sampleRate);
	const ceiling =
		settings.ceilingDb === null || settings.ceilingDb === undefined
			? Infinity
			: gainOfDb(settings.ceilingDb) * CEILING_MARGIN;
	let reductionDb = state.reductionDb;
	for (let frame = 0; frame < frames; frame++) {
		let peak = 0;
		for (let channel = 0; channel < channels; channel++) {
			const sample = Math.abs(input[channel][frame]);
			if (sample > peak) peak = sample;
		}
		const levelDb = peak > 0 ? 20 * Math.log10(peak) : SILENCE_DB;
		const target = curveReductionDb(
			levelDb,
			settings.threshold,
			settings.ratio,
			settings.knee,
		);
		const keep = target < reductionDb ? attack : release;
		reductionDb = target + keep * (reductionDb - target);
		let gain = gainOfDb(reductionDb + settings.makeupDb);
		// The ceiling holds at once on the loudest channel, so no sample passes it even
		// before the smoothed reduction has caught up.
		if (peak * gain > ceiling) gain = ceiling / peak;
		for (let channel = 0; channel < channels; channel++)
			output[channel][frame] = input[channel][frame] * gain;
	}
	state.reductionDb = reductionDb;
	return state;
}

const NEUTRAL = {
	threshold: 0,
	ratio: 1,
	knee: 0,
	attack: 0.003,
	release: 0.25,
	makeupDb: 0,
	ceilingDb: null,
};

if (
	typeof AudioWorkletProcessor !== "undefined" &&
	typeof registerProcessor === "function"
) {
	class KinoraDynamicsProcessor extends AudioWorkletProcessor {
		constructor(options) {
			super();
			this.settings = options?.processorOptions?.settings ?? NEUTRAL;
			this.state = createDynamicsState();
			this.port.onmessage = (event) => {
				this.settings = event.data;
			};
		}

		process(inputs, outputs) {
			const output = outputs[0] ?? [];
			// globalThis.sampleRate is the rate of the worklet's audio context.
			processDynamics(
				inputs[0] ?? [],
				output,
				this.settings,
				this.state,
				globalThis.sampleRate,
			);
			return true;
		}
	}
	registerProcessor(PROCESSOR_NAME, KinoraDynamicsProcessor);
}
