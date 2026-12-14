import api from "../api";
import { saveShowPreferences, type ShowPreferenceKind } from "./playback";

// The player settings of a profile: audio processing, picture adjustments and the music
// player's repeat, shuffle and crossfade. The server stores what differs from the defaults
// and always answers the full object. A title can override audio and picture.

export type DialogLevel = "off" | "low" | "medium" | "high";
export type NightMode = "off" | "light" | "strong";
export type DownmixMode = "auto" | "stereo" | "dialogStereo" | "mono";
export type AspectMode =
	| "fit"
	| "fill"
	| "zoom"
	| "stretch"
	| "4:3"
	| "16:9"
	| "21:9";
export type RepeatMode = "off" | "all" | "one";

export interface EqSettings {
	// A built-in preset id, custom:<id> for a saved preset, or custom for unsaved bands.
	preset: string;
	// Gains in dB for the bands of EQ_BAND_HZ, in that order.
	bands: number[];
}

export interface AudioSettings {
	dialog: DialogLevel;
	night: NightMode;
	leveling: boolean;
	eq: EqSettings;
	// Percent, 100 plays at the source level.
	boost: number;
	downmix: DownmixMode;
	// -100 is fully left, 100 fully right.
	balance: number;
	// Positive plays the audio later than the picture.
	delayMs: number;
	// Used by the TV only. Kept so a save from the web never drops it.
	keepSurroundOverArc: boolean;
}

export interface PictureSettings {
	brightness: number;
	contrast: number;
	saturation: number;
	aspect: AspectMode;
}

export interface MusicSettings {
	repeat: RepeatMode;
	shuffle: boolean;
	crossfadeSeconds: number;
}

export interface PlayerSettings {
	audio: AudioSettings;
	picture: PictureSettings;
	music: MusicSettings;
}

// A partial override of a title, audio and picture only.
export interface TitlePlayerSettings {
	audio?: Partial<AudioSettings>;
	picture?: Partial<PictureSettings>;
}

// A profile change. Fields left out keep their stored value.
export interface PlayerSettingsPatch {
	audio?: Partial<AudioSettings>;
	picture?: Partial<PictureSettings>;
	music?: Partial<MusicSettings>;
}

export interface EqPreset {
	id: string;
	name: string;
	bands: number[];
}

// Measured loudness of the session's audio stream.
export interface PlaybackLoudness {
	integrated: number;
	truePeak: number | null;
	range: number | null;
}

// Band centers in Hz. The first is a low shelf, the last a high shelf, the rest peaking filters.
export const EQ_BAND_HZ = [
	31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000,
] as const;
export const EQ_GAIN_LIMIT_DB = 12;
export const EQ_PRESET_LIMIT = 20;
export const EQ_PRESET_NAME_LIMIT = 40;
export const CUSTOM_PRESET_PREFIX = "custom:";
export const UNSAVED_PRESET = "custom";

export const BOOST_MIN = 100;
export const BOOST_MAX = 200;
export const BALANCE_LIMIT = 100;
export const DELAY_LIMIT_MS = 2000;
export const DELAY_STEP_MS = 25;
export const BRIGHTNESS_LIMIT = 50;
export const CONTRAST_LIMIT = 50;
export const SATURATION_LIMIT = 100;
export const CROSSFADE_MAX_SECONDS = 12;
// The loudness every title is leveled to, and the most leveling may change it.
export const LEVELING_TARGET_LUFS = -20;
export const LEVELING_LIMIT_DB = 12;

export const BUILT_IN_EQ_PRESETS: Array<{
	id: string;
	label: string;
	bands: number[];
}> = [
	{ id: "flat", label: "Flat (off)", bands: [0, 0, 0, 0, 0, 0, 0, 0, 0, 0] },
	{ id: "voice", label: "Voice", bands: [-3, -2, -1, 0, 2, 4, 4, 3, 1, 0] },
	{
		id: "bassBoost",
		label: "Bass boost",
		bands: [6, 5, 4, 2, 0, 0, 0, 0, 0, 0],
	},
	{
		id: "trebleBoost",
		label: "Treble boost",
		bands: [0, 0, 0, 0, 0, 1, 2, 4, 5, 6],
	},
	{
		id: "smallSpeakers",
		label: "Small speakers",
		bands: [-4, -3, -1, 1, 2, 3, 3, 2, 1, 0],
	},
	{
		id: "headphones",
		label: "Headphones",
		bands: [3, 2, 1, 0, -1, 0, 1, 2, 3, 2],
	},
	{
		id: "lateNight",
		label: "Late night",
		bands: [-4, -3, -2, 0, 1, 3, 3, 2, 0, -1],
	},
];

const FLAT_BANDS = BUILT_IN_EQ_PRESETS[0].bands;

export const DEFAULT_AUDIO_SETTINGS: AudioSettings = {
	dialog: "off",
	night: "off",
	leveling: false,
	eq: { preset: "flat", bands: [...FLAT_BANDS] },
	boost: 100,
	downmix: "auto",
	balance: 0,
	delayMs: 0,
	keepSurroundOverArc: false,
};

export const DEFAULT_PICTURE_SETTINGS: PictureSettings = {
	brightness: 0,
	contrast: 0,
	saturation: 0,
	aspect: "fit",
};

export const DEFAULT_MUSIC_SETTINGS: MusicSettings = {
	repeat: "off",
	shuffle: false,
	crossfadeSeconds: 0,
};

export const DEFAULT_PLAYER_SETTINGS: PlayerSettings = {
	audio: DEFAULT_AUDIO_SETTINGS,
	picture: DEFAULT_PICTURE_SETTINGS,
	music: DEFAULT_MUSIC_SETTINGS,
};

const DIALOG_LEVELS: DialogLevel[] = ["off", "low", "medium", "high"];
const NIGHT_MODES: NightMode[] = ["off", "light", "strong"];
const DOWNMIX_MODES: DownmixMode[] = ["auto", "stereo", "dialogStereo", "mono"];
export const ASPECT_MODES: AspectMode[] = [
	"fit",
	"fill",
	"zoom",
	"stretch",
	"4:3",
	"16:9",
	"21:9",
];
const REPEAT_MODES: RepeatMode[] = ["off", "all", "one"];

type Raw = Record<string, unknown>;

function objectOf(value: unknown): Raw {
	return value && typeof value === "object" ? (value as Raw) : {};
}

function pick<T extends string>(options: T[], value: unknown, fallback: T): T {
	return options.includes(value as T) ? (value as T) : fallback;
}

function clampNumber(
	value: unknown,
	min: number,
	max: number,
	fallback: number,
): number {
	const number = typeof value === "number" ? value : Number.NaN;
	if (!Number.isFinite(number)) return fallback;
	return Math.min(Math.max(number, min), max);
}

function clampInteger(
	value: unknown,
	min: number,
	max: number,
	fallback: number,
): number {
	return Math.round(clampNumber(value, min, max, fallback));
}

// A band gain rounded to one decimal inside the allowed range.
export function clampBandGain(value: unknown): number {
	const gain = clampNumber(value, -EQ_GAIN_LIMIT_DB, EQ_GAIN_LIMIT_DB, 0);
	return Math.round(gain * 10) / 10;
}

export function normalizeBands(value: unknown): number[] {
	const list = Array.isArray(value) ? value : [];
	return EQ_BAND_HZ.map((_, index) => clampBandGain(list[index]));
}

// A delay rounded to the step inside the allowed range.
export function clampDelayMs(value: unknown): number {
	const delay = clampNumber(value, -DELAY_LIMIT_MS, DELAY_LIMIT_MS, 0);
	return Math.round(delay / DELAY_STEP_MS) * DELAY_STEP_MS;
}

export function normalizeAudioSettings(raw: unknown): AudioSettings {
	const value = objectOf(raw);
	const eq = objectOf(value.eq);
	const bands = normalizeBands(eq.bands);
	return {
		dialog: pick(
			DIALOG_LEVELS,
			value.dialog,
			DEFAULT_AUDIO_SETTINGS.dialog,
		),
		night: pick(NIGHT_MODES, value.night, DEFAULT_AUDIO_SETTINGS.night),
		leveling: value.leveling === true,
		eq: {
			preset:
				typeof eq.preset === "string" && eq.preset
					? eq.preset
					: DEFAULT_AUDIO_SETTINGS.eq.preset,
			bands,
		},
		boost: clampInteger(value.boost, BOOST_MIN, BOOST_MAX, BOOST_MIN),
		downmix: pick(
			DOWNMIX_MODES,
			value.downmix,
			DEFAULT_AUDIO_SETTINGS.downmix,
		),
		balance: clampInteger(value.balance, -BALANCE_LIMIT, BALANCE_LIMIT, 0),
		delayMs: clampDelayMs(value.delayMs),
		keepSurroundOverArc: value.keepSurroundOverArc === true,
	};
}

export function normalizePictureSettings(raw: unknown): PictureSettings {
	const value = objectOf(raw);
	return {
		brightness: clampInteger(
			value.brightness,
			-BRIGHTNESS_LIMIT,
			BRIGHTNESS_LIMIT,
			0,
		),
		contrast: clampInteger(
			value.contrast,
			-CONTRAST_LIMIT,
			CONTRAST_LIMIT,
			0,
		),
		saturation: clampInteger(
			value.saturation,
			-SATURATION_LIMIT,
			SATURATION_LIMIT,
			0,
		),
		aspect: pick(
			ASPECT_MODES,
			value.aspect,
			DEFAULT_PICTURE_SETTINGS.aspect,
		),
	};
}

export function normalizeMusicSettings(raw: unknown): MusicSettings {
	const value = objectOf(raw);
	return {
		repeat: pick(REPEAT_MODES, value.repeat, DEFAULT_MUSIC_SETTINGS.repeat),
		shuffle: value.shuffle === true,
		crossfadeSeconds: clampInteger(
			value.crossfadeSeconds,
			0,
			CROSSFADE_MAX_SECONDS,
			0,
		),
	};
}

// The full settings from a server answer, with defaults for anything missing or unknown.
export function normalizePlayerSettings(raw: unknown): PlayerSettings {
	const value = objectOf(raw);
	return {
		audio: normalizeAudioSettings(value.audio),
		picture: normalizePictureSettings(value.picture),
		music: normalizeMusicSettings(value.music),
	};
}

// Settings with a title's partial override laid over them. The music block stays the profile's.
export function mergePlayerSettings(
	base: PlayerSettings,
	override: TitlePlayerSettings | null | undefined,
): PlayerSettings {
	if (!override) return base;
	return {
		audio: normalizeAudioSettings({
			...base.audio,
			...(override.audio ?? {}),
			eq: override.audio?.eq ?? base.audio.eq,
		}),
		picture: normalizePictureSettings({
			...base.picture,
			...(override.picture ?? {}),
		}),
		music: base.music,
	};
}

export function normalizeEqPresets(raw: unknown): EqPreset[] {
	if (!Array.isArray(raw)) return [];
	const presets: EqPreset[] = [];
	for (const entry of raw) {
		const value = objectOf(entry);
		const id =
			typeof value.id === "string" || typeof value.id === "number"
				? String(value.id)
				: "";
		const name = typeof value.name === "string" ? value.name.trim() : "";
		if (!id || !name) continue;
		presets.push({
			id,
			name: name.slice(0, EQ_PRESET_NAME_LIMIT),
			bands: normalizeBands(value.bands),
		});
	}
	return presets.slice(0, EQ_PRESET_LIMIT);
}

function sameBands(first: number[], second: number[]): boolean {
	return (
		first.length === second.length &&
		first.every((gain, index) => Math.abs(gain - second[index]) < 0.05)
	);
}

// The preset id that matches a set of bands: a built-in preset, a saved one, or custom.
export function presetIdForBands(
	bands: number[],
	customPresets: EqPreset[],
	current?: string,
): string {
	// The current choice wins when it still matches, so a saved preset equal to a
	// built-in one keeps its own name.
	if (current) {
		const named = presetBands(current, customPresets);
		if (named && sameBands(named, bands)) return current;
	}
	const builtIn = BUILT_IN_EQ_PRESETS.find((preset) =>
		sameBands(preset.bands, bands),
	);
	if (builtIn) return builtIn.id;
	const custom = customPresets.find((preset) =>
		sameBands(preset.bands, bands),
	);
	if (custom) return `${CUSTOM_PRESET_PREFIX}${custom.id}`;
	return UNSAVED_PRESET;
}

// The bands of a preset id, or null when it names no known preset.
export function presetBands(
	presetId: string,
	customPresets: EqPreset[],
): number[] | null {
	if (presetId.startsWith(CUSTOM_PRESET_PREFIX)) {
		const id = presetId.slice(CUSTOM_PRESET_PREFIX.length);
		return customPresets.find((preset) => preset.id === id)?.bands ?? null;
	}
	const builtIn = BUILT_IN_EQ_PRESETS.find(
		(preset) => preset.id === presetId,
	);
	return builtIn ? [...builtIn.bands] : null;
}

// Whether any audio option that changes the sound is on. Leveling and the audio delay are
// left out, since they never break pass-through on the TV.
export function isAudioProcessingOn(audio: AudioSettings): boolean {
	return (
		audio.dialog !== "off" ||
		audio.night !== "off" ||
		audio.eq.bands.some((gain) => gain !== 0) ||
		audio.boost !== BOOST_MIN ||
		audio.downmix !== "auto" ||
		audio.balance !== 0
	);
}

export function isAudioAtDefaults(audio: AudioSettings): boolean {
	return (
		!isAudioProcessingOn(audio) && !audio.leveling && audio.delayMs === 0
	);
}

export function isPictureAtDefaults(picture: PictureSettings): boolean {
	return (
		picture.brightness === 0 &&
		picture.contrast === 0 &&
		picture.saturation === 0 &&
		picture.aspect === "fit"
	);
}

// The leveling gain in dB for a measured loudness, or zero when it is unknown.
export function levelingGainDb(
	loudness: PlaybackLoudness | null | undefined,
): number {
	const integrated = loudness?.integrated;
	if (typeof integrated !== "number" || !Number.isFinite(integrated))
		return 0;
	return Math.min(
		Math.max(LEVELING_TARGET_LUFS - integrated, -LEVELING_LIMIT_DB),
		LEVELING_LIMIT_DB,
	);
}

// A new id for a saved preset, unique within the list.
export function newPresetId(existing: EqPreset[]): string {
	const taken = new Set(existing.map((preset) => preset.id));
	for (;;) {
		const id = Math.random().toString(36).slice(2, 10);
		if (id && !taken.has(id)) return id;
	}
}

// Saves part of the profile's player settings. Fields left out keep their stored value.
export async function saveProfilePlayerSettings(
	profileId: number,
	patch: PlayerSettingsPatch | null,
): Promise<void> {
	await api.patch(`/profiles/${profileId}`, { playerSettings: patch });
}

// Replaces the profile's saved equalizer presets.
export async function saveProfileEqPresets(
	profileId: number,
	presets: EqPreset[],
): Promise<void> {
	await api.patch(`/profiles/${profileId}`, { eqPresets: presets });
}

// Saves the override of a title, or forgets it with null.
export async function saveTitlePlayerSettings(
	kind: ShowPreferenceKind,
	id: number,
	override: TitlePlayerSettings | null,
): Promise<void> {
	await saveShowPreferences(kind, id, { playerSettings: override });
}
