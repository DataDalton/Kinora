import type {
	AudioSettings,
	DialogLevel,
	NightMode,
} from "../api/playerSettings";
import {
	BOOST_MIN,
	DELAY_LIMIT_MS,
	EQ_BAND_HZ,
	isAudioProcessingOn,
} from "../api/playerSettings";
import {
	LIMITER_ATTACK_SECONDS,
	LIMITER_KNEE_DB,
	LIMITER_RATIO,
	LIMITER_RELEASE_SECONDS,
	limiterMakeupDb,
} from "./replayGain";

// The math of the player's audio options, shared by the Web Audio graph and its tests. Every
// value follows the player features contract, so the TV and the web sound the same.

export type ChannelRole =
	| "M"
	| "L"
	| "R"
	| "C"
	| "LFE"
	| "SL"
	| "SR"
	| "BL"
	| "BR"
	| "BC";

// The speaker of each decoded channel, in the order browsers decode them.
export function channelRoles(count: number): ChannelRole[] {
	switch (Math.max(1, Math.min(8, Math.round(count) || 1))) {
		case 1:
			return ["M"];
		case 2:
			return ["L", "R"];
		case 3:
			return ["L", "R", "C"];
		case 4:
			return ["L", "R", "SL", "SR"];
		case 5:
			return ["L", "R", "C", "SL", "SR"];
		case 6:
			return ["L", "R", "C", "LFE", "SL", "SR"];
		case 7:
			return ["L", "R", "C", "LFE", "BC", "SL", "SR"];
		default:
			return ["L", "R", "C", "LFE", "BL", "BR", "SL", "SR"];
	}
}

const LEFT_ROLES: ChannelRole[] = ["L", "SL", "BL"];
const RIGHT_ROLES: ChannelRole[] = ["R", "SR", "BR"];
const SURROUND_ROLES: ChannelRole[] = ["SL", "SR", "BL", "BR", "BC"];

export function dbToGain(db: number): number {
	return Math.pow(10, db / 20);
}

// -3 dB as a linear factor, the ITU fold-down level.
export const MINUS_3_DB = Math.SQRT1_2;

const DIALOG_CENTER_DB: Record<Exclude<DialogLevel, "off">, number> = {
	low: 3,
	medium: 6,
	high: 9,
};
const DIALOG_OTHERS_DB: Record<Exclude<DialogLevel, "off">, number> = {
	low: -1,
	medium: -2,
	high: -3,
};
const DIALOG_MID_DB: Record<Exclude<DialogLevel, "off">, number> = {
	low: 2,
	medium: 4,
	high: 6,
};
const DIALOG_SIDE_DB: Record<Exclude<DialogLevel, "off">, number> = {
	low: -2,
	medium: -4,
	high: -6,
};
const DIALOG_PEAK_DB: Record<Exclude<DialogLevel, "off">, number> = {
	low: 2,
	medium: 3,
	high: 4,
};
export const DIALOG_PEAK_HZ = 2500;
export const DIALOG_PEAK_Q = 1;
export const EQ_PEAK_Q = 1.4;

export interface ChannelMatrix {
	// Gains from each input channel to each output channel, rows by output.
	rows: number[][];
	inputs: number;
	outputs: number;
}

function hasCenter(roles: ChannelRole[]): boolean {
	return roles.includes("C");
}

// Most channels a Web Audio graph carries, the 7.1 layout.
export const MAX_GRAPH_CHANNELS = 8;

const FIVE_ONE_CHANNELS = 6;

// How the first stage shapes the channels. Keep passes every channel, fiveOne folds the
// back channels of 6.1 and 7.1 into the sides, and the others fold into left and right.
type Fold = "keep" | "fiveOne" | "stereo" | "dialogStereo" | "mono";

// The fold for the settings and the channels the output takes. Automatic keeps every
// channel the output can play and folds only what it cannot.
function foldOf(
	audio: AudioSettings,
	channelCount: number,
	maxOutputs: number,
): Fold {
	if (audio.downmix !== "auto") return audio.downmix;
	const inputs = channelRoles(channelCount).length;
	if (inputs <= maxOutputs) return "keep";
	if (maxOutputs >= FIVE_ONE_CHANNELS && inputs > FIVE_ONE_CHANNELS)
		return "fiveOne";
	return "stereo";
}

// The channel matrix of the first stage, carrying the dialog gains, the downmix and mid and
// side. All of them are linear, so they fold into a single mix of input channels into output
// channels. Balance is its own stage later in the chain. maxOutputs is the most channels the
// output device takes.
export function channelMatrix(
	audio: AudioSettings,
	channelCount: number,
	maxOutputs: number = MAX_GRAPH_CHANNELS,
): ChannelMatrix {
	const roles = channelRoles(channelCount);
	const inputs = roles.length;
	const center = hasCenter(roles);
	const dialog = audio.dialog;
	const fold = foldOf(audio, channelCount, maxOutputs);

	// Per input gains of dialog with a center channel.
	const inputGain = roles.map((role) => {
		if (dialog === "off" || !center || role === "LFE") return 1;
		return dbToGain(
			role === "C" ? DIALOG_CENTER_DB[dialog] : DIALOG_OTHERS_DB[dialog],
		);
	});

	let rows: number[][];
	let leftRows: number[];
	let rightRows: number[];
	if (fold === "keep") {
		rows = roles.map((_, output) =>
			roles.map((__, input) => (input === output ? 1 : 0)),
		);
		leftRows = roles.flatMap((role, index) =>
			LEFT_ROLES.includes(role) ? [index] : [],
		);
		rightRows = roles.flatMap((role, index) =>
			RIGHT_ROLES.includes(role) ? [index] : [],
		);
	} else if (fold === "fiveOne") {
		// Back channels join the side of their own half at -3 dB, a back center both sides.
		const outputs = channelRoles(FIVE_ONE_CHANNELS);
		rows = outputs.map((target) =>
			roles.map((role) => {
				if (role === target) return 1;
				if (target === "SL" && role === "BL") return MINUS_3_DB;
				if (target === "SR" && role === "BR") return MINUS_3_DB;
				if ((target === "SL" || target === "SR") && role === "BC")
					return MINUS_3_DB;
				return 0;
			}),
		);
		leftRows = [0, 4];
		rightRows = [1, 5];
	} else {
		const centerLevel = fold === "dialogStereo" ? 1 : MINUS_3_DB;
		const surroundLevel = fold === "dialogStereo" ? 0.5 : MINUS_3_DB;
		const left = roles.map((role) => {
			if (role === "L" || role === "M") return 1;
			if (role === "C") return centerLevel;
			if (role === "BC") return surroundLevel * MINUS_3_DB;
			if (LEFT_ROLES.includes(role)) return surroundLevel;
			return 0;
		});
		const right = roles.map((role) => {
			if (role === "R" || role === "M") return 1;
			if (role === "C") return centerLevel;
			if (role === "BC") return surroundLevel * MINUS_3_DB;
			if (RIGHT_ROLES.includes(role)) return surroundLevel;
			return 0;
		});
		rows = [left, right];
		leftRows = [0];
		rightRows = [1];
	}
	rows = rows.map((row) => row.map((gain, input) => gain * inputGain[input]));

	// Dialog without a center channel works on the mid and side of the front pair.
	if (dialog !== "off" && !center && leftRows.length && rightRows.length) {
		const mid = dbToGain(DIALOG_MID_DB[dialog]);
		const side = dbToGain(DIALOG_SIDE_DB[dialog]);
		const same = (mid + side) / 2;
		const cross = (mid - side) / 2;
		const leftIndex = leftRows[0];
		const rightIndex = rightRows[0];
		const left = rows[leftIndex];
		const right = rows[rightIndex];
		rows[leftIndex] = left.map(
			(gain, input) => same * gain + cross * right[input],
		);
		rows[rightIndex] = right.map(
			(gain, input) => cross * left[input] + same * gain,
		);
	}

	if (fold === "mono") {
		const sum = rows[0].map(
			(gain, input) => MINUS_3_DB * (gain + rows[1][input]),
		);
		rows = [sum, [...sum]];
	}

	return { rows, inputs, outputs: rows.length };
}

// The speaker of each channel the first stage puts out.
export function mixOutputRoles(
	audio: AudioSettings,
	channelCount: number,
	maxOutputs: number = MAX_GRAPH_CHANNELS,
): ChannelRole[] {
	const fold = foldOf(audio, channelCount, maxOutputs);
	if (fold === "keep") return channelRoles(channelCount);
	if (fold === "fiveOne") return channelRoles(FIVE_ONE_CHANNELS);
	return ["L", "R"];
}

// The balance stage, a square matrix over the given channels. Like a Web Audio
// StereoPannerNode on stereo input, the side turned down is folded into the other one with
// equal power, and every channel besides front left and right passes as it is. Without a
// front pair the matrix leaves the sound alone.
export function balanceMatrix(
	balance: number,
	roles: ChannelRole[],
): ChannelMatrix {
	const size = roles.length;
	const rows: number[][] = roles.map((_, output) =>
		roles.map((__, input) => (input === output ? 1 : 0)),
	);
	const left = roles.indexOf("L");
	const right = roles.indexOf("R");
	const pan = Math.min(Math.max(balance / 100, -1), 1);
	if (pan !== 0 && left >= 0 && right >= 0) {
		if (pan < 0) {
			const angle = ((pan + 1) * Math.PI) / 2;
			rows[left][right] = Math.cos(angle);
			rows[right][right] = Math.sin(angle);
		} else {
			const angle = (pan * Math.PI) / 2;
			rows[left][left] = Math.cos(angle);
			rows[right][left] = Math.sin(angle);
		}
	}
	return { rows, inputs: size, outputs: size };
}

// The peaking boost of dialog on a source without a center channel, in dB.
export function dialogPeakDb(
	audio: AudioSettings,
	channelCount: number,
): number {
	if (audio.dialog === "off") return 0;
	if (hasCenter(channelRoles(channelCount))) return 0;
	return DIALOG_PEAK_DB[audio.dialog];
}

export interface FilterSpec {
	type: "lowshelf" | "peaking" | "highshelf";
	frequency: number;
	gain: number;
	Q: number;
}

// One filter per equalizer band, a low shelf first and a high shelf last.
export function eqFilters(bands: number[]): FilterSpec[] {
	const last = EQ_BAND_HZ.length - 1;
	return EQ_BAND_HZ.map((frequency, index) => ({
		type:
			index === 0 ? "lowshelf" : index === last ? "highshelf" : "peaking",
		frequency,
		gain: bands[index] ?? 0,
		Q: EQ_PEAK_Q,
	}));
}

export interface CompressorSpec {
	threshold: number;
	ratio: number;
	knee: number;
	attack: number;
	release: number;
	// Gain after the compressor in dB, with the compressor's own makeup taken back out.
	postGainDb: number;
}

// A compressor that leaves the signal as it is.
export const NEUTRAL_COMPRESSOR: CompressorSpec = {
	threshold: 0,
	ratio: 1,
	knee: 0,
	attack: 0.003,
	release: 0.25,
	postGainDb: 0,
};

const NIGHT: Record<
	Exclude<NightMode, "off">,
	Omit<CompressorSpec, "postGainDb"> & { makeupDb: number }
> = {
	light: {
		threshold: -24,
		ratio: 3,
		knee: 6,
		attack: 0.01,
		release: 0.25,
		makeupDb: 4,
	},
	strong: {
		threshold: -30,
		ratio: 6,
		knee: 6,
		attack: 0.005,
		release: 0.2,
		makeupDb: 8,
	},
};

// The night mode compressor. Browsers raise a compressor's output on their own, so the gain
// after it is the contract's makeup less that.
export function nightCompressor(night: NightMode): CompressorSpec {
	if (night === "off") return NEUTRAL_COMPRESSOR;
	const { makeupDb, ...spec } = NIGHT[night];
	return {
		...spec,
		postGainDb: makeupDb - limiterMakeupDb(spec.threshold, spec.ratio),
	};
}

// The settings of the linked dynamics worklet: a compressor curve, its smoothing, the gain
// after it, and an optional hard ceiling no output sample passes. Unlike the browser's own
// compressor the worklet adds no makeup of its own, so makeupDb is the contract's value.
export interface DynamicsSettings {
	threshold: number;
	ratio: number;
	knee: number;
	attack: number;
	release: number;
	makeupDb: number;
	ceilingDb: number | null;
}

// Dynamics that leave the signal as it is.
export const NEUTRAL_DYNAMICS: DynamicsSettings = {
	threshold: 0,
	ratio: 1,
	knee: 0,
	attack: NEUTRAL_COMPRESSOR.attack,
	release: NEUTRAL_COMPRESSOR.release,
	makeupDb: 0,
	ceilingDb: null,
};

// The night mode stage of the worklet.
export function nightDynamics(night: NightMode): DynamicsSettings {
	if (night === "off") return NEUTRAL_DYNAMICS;
	return { ...NIGHT[night], ceilingDb: null };
}

export const OUTPUT_LIMIT_DB = -1;

// The limiter at -1 dBFS, last in the chain while any processing is on.
export function outputLimiter(on: boolean): CompressorSpec {
	if (!on) return NEUTRAL_COMPRESSOR;
	return {
		threshold: OUTPUT_LIMIT_DB,
		ratio: LIMITER_RATIO,
		knee: LIMITER_KNEE_DB,
		attack: LIMITER_ATTACK_SECONDS,
		release: LIMITER_RELEASE_SECONDS,
		postGainDb: -limiterMakeupDb(OUTPUT_LIMIT_DB),
	};
}

// The limiter stage of the worklet, holding every sample at or under -1 dBFS while any
// processing is on.
export function limiterDynamics(on: boolean): DynamicsSettings {
	if (!on) return NEUTRAL_DYNAMICS;
	return {
		threshold: OUTPUT_LIMIT_DB,
		ratio: LIMITER_RATIO,
		knee: LIMITER_KNEE_DB,
		attack: LIMITER_ATTACK_SECONDS,
		release: LIMITER_RELEASE_SECONDS,
		makeupDb: 0,
		ceilingDb: OUTPUT_LIMIT_DB,
	};
}

// The web plays audio later than the picture only. A negative delay set on the TV plays at zero.
export function webDelaySeconds(audio: AudioSettings): number {
	return Math.min(Math.max(audio.delayMs, 0), DELAY_LIMIT_MS) / 1000;
}

// Whether the settings need the element inside Web Audio. A lowering leveling gain can use
// the element volume, a raising one cannot.
export function needsAudioGraph(
	audio: AudioSettings,
	levelingDb: number,
): boolean {
	return (
		isAudioProcessingOn(audio) ||
		webDelaySeconds(audio) > 0 ||
		levelingDb > 0
	);
}

// Gain in dB of leveling and boost together.
export function loudnessGainDb(
	audio: AudioSettings,
	levelingDb: number,
): number {
	return levelingDb + 20 * Math.log10(audio.boost / BOOST_MIN);
}
