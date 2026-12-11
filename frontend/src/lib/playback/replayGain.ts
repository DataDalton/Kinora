import { getTrackGain, type TrackGain } from "../api/musicLibrary";

// ReplayGain of library tracks for the music player. The server answers the gain the
// profile's mode applies, already limited by the track's peak, and the peaks it came from.
// The player turns decibels into a gain factor and sets a limiter at the peak after gain.
// Answers are kept per track until the mode changes.

// The gain of one track, in decibels, and the linear true peak it was limited by.
export interface GainPlan {
	gainDb: number | null;
	peak: number | null;
}

export const NO_GAIN: GainPlan = { gainDb: null, peak: null };

// The limiter threshold for a raising gain on a track whose peak is unknown.
export const UNKNOWN_PEAK_CEILING_DB = -1;
// DynamicsCompressorNode accepts thresholds in this range.
const MIN_THRESHOLD_DB = -100;
const MAX_THRESHOLD_DB = 0;
// Settings of the compressor used as a brick-wall limiter.
export const LIMITER_RATIO = 20;
export const LIMITER_KNEE_DB = 0;
export const LIMITER_ATTACK_SECONDS = 0.001;
export const LIMITER_RELEASE_SECONDS = 0.05;
// The Web Audio specification raises the compressor output by its full range gain to this power.
const MAKEUP_EXPONENT = 0.6;

const cache = new Map<number, Promise<GainPlan>>();

function finite(value: number | null | undefined): value is number {
	return typeof value === "number" && Number.isFinite(value);
}

// The linear factor of a gain in decibels. No gain is a factor of one.
export function gainFactor(gainDb: number | null | undefined): number {
	return finite(gainDb) ? Math.pow(10, gainDb / 20) : 1;
}

// The element volume for the listener's volume and a track's gain factor. The element
// cannot play louder than its full volume, so a raising gain is capped there.
export function gainedVolume(volume: number, factor: number): number {
	return Math.min(Math.max(volume * factor, 0), 1);
}

// The plan the server's answer describes. Album mode uses the album peak when the album
// gain applied, and the track peak otherwise, like the server does.
export function planOf(gain: TrackGain | null | undefined): GainPlan {
	if (!gain || gain.mode === "off" || !finite(gain.gainDb)) return NO_GAIN;
	const albumApplied = gain.mode === "album" && finite(gain.albumGain);
	const peak = albumApplied
		? (gain.albumPeak ?? gain.trackPeak)
		: gain.trackPeak;
	return {
		gainDb: gain.gainDb,
		peak: finite(peak) && peak > 0 ? peak : null,
	};
}

// The limiter threshold in dBFS, at the track's true peak after its gain, so the limiter
// only acts on what would pass that peak and nothing passes full scale.
export function limiterThresholdDb(plan: GainPlan): number {
	const gainDb = finite(plan.gainDb) ? plan.gainDb : 0;
	if (finite(plan.peak) && plan.peak > 0) {
		const peakDb = 20 * Math.log10(plan.peak) + gainDb;
		return Math.min(Math.max(peakDb, MIN_THRESHOLD_DB), MAX_THRESHOLD_DB);
	}
	return gainDb > 0 ? UNKNOWN_PEAK_CEILING_DB : MAX_THRESHOLD_DB;
}

// The gain in dB a DynamicsCompressorNode adds to its output on its own, which the graph
// takes back out so the limiter never raises the level. With a hard knee, a full scale
// input comes out at threshold + (0 - threshold) / ratio.
export function limiterMakeupDb(
	thresholdDb: number,
	ratio: number = LIMITER_RATIO,
): number {
	const fullRangeGainDb = thresholdDb * (1 - 1 / ratio);
	return -fullRangeGainDb * MAKEUP_EXPONENT;
}

// The gain plan of a track, or no gain when the mode is off, the track has none, or the
// request fails.
export function loadTrackGainPlan(trackId: number): Promise<GainPlan> {
	let pending = cache.get(trackId);
	if (!pending) {
		pending = getTrackGain(trackId).then(planOf, () => {
			cache.delete(trackId);
			return NO_GAIN;
		});
		cache.set(trackId, pending);
	}
	return pending;
}

// The gain of a track in decibels, or null when the mode is off or the track has none.
export async function loadTrackGain(trackId: number): Promise<number | null> {
	return (await loadTrackGainPlan(trackId)).gainDb;
}

const listeners = new Set<() => void>();

// Forgets every gain, after the profile's ReplayGain mode changed.
export function clearGainCache(): void {
	cache.clear();
	listeners.forEach((listener) => listener());
}

export function onGainModeChange(listener: () => void): () => void {
	listeners.add(listener);
	return () => {
		listeners.delete(listener);
	};
}
