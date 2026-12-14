"use client";

import { RotateCcw } from "lucide-react";
import SelectDropdown, { type SelectOption } from "@/components/SelectDropdown";
import RangeField from "@/components/player/RangeField";
import {
	ASPECT_OPTIONS,
	BALANCE_STEP,
	balanceText,
	BOOST_STEP,
	delayText,
	DIALOG_OPTIONS,
	DOWNMIX_OPTIONS,
	NIGHT_OPTIONS,
} from "@/components/player/PlayerSettingsPages";
import {
	BALANCE_LIMIT,
	BOOST_MAX,
	BOOST_MIN,
	BRIGHTNESS_LIMIT,
	BUILT_IN_EQ_PRESETS,
	CONTRAST_LIMIT,
	CROSSFADE_MAX_SECONDS,
	CUSTOM_PRESET_PREFIX,
	DEFAULT_PLAYER_SETTINGS,
	DELAY_LIMIT_MS,
	DELAY_STEP_MS,
	isAudioAtDefaults,
	isPictureAtDefaults,
	presetBands,
	presetIdForBands,
	SATURATION_LIMIT,
	UNSAVED_PRESET,
	type AudioSettings,
	type EqPreset,
	type MusicSettings,
	type PictureSettings,
	type PlayerSettings,
	type RepeatMode,
} from "@/lib/api/playerSettings";

const REPEAT_CHOICES: SelectOption<RepeatMode>[] = [
	{ value: "off", label: "Off" },
	{ value: "all", label: "Repeat the queue" },
	{ value: "one", label: "Repeat the track" },
];

function signed(value: number): string {
	return value > 0 ? `+${value}` : String(value);
}

function SwitchRow({
	label,
	hint,
	checked,
	onChange,
}: {
	label: string;
	hint: string;
	checked: boolean;
	onChange: (value: boolean) => void;
}) {
	return (
		<div className="flex items-center justify-between gap-4">
			<div className="min-w-0">
				<p className="font-medium">{label}</p>
				<p className="text-sm text-muted-foreground">{hint}</p>
			</div>
			<button
				type="button"
				role="switch"
				aria-checked={checked}
				aria-label={label}
				onClick={() => onChange(!checked)}
				className={`watch-focus relative inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-colors cursor-pointer ${
					checked ? "bg-primary" : "bg-muted"
				}`}
			>
				<span
					className={`inline-block h-4 w-4 transform rounded-full bg-white transition-transform ${
						checked ? "translate-x-6" : "translate-x-1"
					}`}
				/>
			</button>
		</div>
	);
}

function Field({
	label,
	children,
}: {
	label: string;
	children: React.ReactNode;
}) {
	return (
		<div className="space-y-2">
			<p className="font-medium">{label}</p>
			{children}
		</div>
	);
}

function ResetButton({
	label,
	disabled,
	onClick,
}: {
	label: string;
	disabled: boolean;
	onClick: () => void;
}) {
	return (
		<button
			type="button"
			onClick={onClick}
			disabled={disabled}
			className="watch-focus inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-muted text-sm font-medium hover:bg-accent transition cursor-pointer disabled:opacity-50"
		>
			<RotateCcw className="w-4 h-4" />
			{label}
		</button>
	);
}

// The equalizer choices of a profile, built-in presets first, then its saved ones.
function presetOptions(
	eqPresets: EqPreset[],
	current: string,
): SelectOption<string>[] {
	const options: SelectOption<string>[] = [
		...BUILT_IN_EQ_PRESETS.map((preset) => ({
			value: preset.id,
			label: preset.label,
		})),
		...eqPresets.map((preset) => ({
			value: `${CUSTOM_PRESET_PREFIX}${preset.id}`,
			label: preset.name,
			description: "Saved preset",
		})),
	];
	if (current === UNSAVED_PRESET)
		options.push({
			value: UNSAVED_PRESET,
			label: "Custom",
			description: "Bands set in the player",
		});
	return options;
}

// The audio, picture and music settings the player starts with for this profile. Each one
// can still change in the player, and a show or movie can keep its own.
export default function PlayerDefaultsSection({
	settings,
	onChange,
	eqPresets,
	dropdownClass,
}: {
	settings: PlayerSettings;
	onChange: (settings: PlayerSettings) => void;
	eqPresets: EqPreset[];
	dropdownClass: string;
}) {
	const { audio, picture, music } = settings;
	const setAudio = (change: Partial<AudioSettings>) =>
		onChange({ ...settings, audio: { ...audio, ...change } });
	const setPicture = (change: Partial<PictureSettings>) =>
		onChange({ ...settings, picture: { ...picture, ...change } });
	const setMusic = (change: Partial<MusicSettings>) =>
		onChange({ ...settings, music: { ...music, ...change } });
	const presetId = presetIdForBands(
		audio.eq.bands,
		eqPresets,
		audio.eq.preset,
	);

	return (
		<section className="space-y-5 p-5 rounded-xl border border-border bg-card">
			<div>
				<p className="font-medium">Player sound and picture</p>
				<p className="text-sm text-muted-foreground">
					Where the player starts for this profile. A show or movie
					can keep its own from the player menu.
				</p>
			</div>

			<div className="grid gap-4 sm:grid-cols-2">
				<Field label="Clear dialog">
					<SelectDropdown
						value={audio.dialog}
						options={DIALOG_OPTIONS}
						onChange={(dialog) => setAudio({ dialog })}
						ariaLabel="Clear dialog"
						className={dropdownClass}
					/>
				</Field>
				<Field label="Night mode">
					<SelectDropdown
						value={audio.night}
						options={NIGHT_OPTIONS}
						onChange={(night) => setAudio({ night })}
						ariaLabel="Night mode"
						className={dropdownClass}
					/>
				</Field>
				<Field label="Downmix">
					<SelectDropdown
						value={audio.downmix}
						options={DOWNMIX_OPTIONS}
						onChange={(downmix) => setAudio({ downmix })}
						ariaLabel="Downmix"
						className={dropdownClass}
					/>
				</Field>
				<Field label="Equalizer">
					<SelectDropdown
						value={presetId}
						options={presetOptions(eqPresets, presetId)}
						onChange={(preset) => {
							const bands = presetBands(preset, eqPresets);
							if (bands) setAudio({ eq: { preset, bands } });
						}}
						ariaLabel="Equalizer"
						className={dropdownClass}
					/>
				</Field>
			</div>
			<SwitchRow
				label="Volume leveling"
				hint="Plays every title at the same loudness once it is measured."
				checked={audio.leveling}
				onChange={(leveling) => setAudio({ leveling })}
			/>
			<div className="grid gap-4 sm:grid-cols-2">
				<RangeField
					label="Volume boost"
					value={audio.boost}
					min={BOOST_MIN}
					max={BOOST_MAX}
					step={BOOST_STEP}
					onChange={(boost) => setAudio({ boost })}
					valueText={`${audio.boost}%`}
				/>
				<RangeField
					label="Balance"
					value={audio.balance}
					min={-BALANCE_LIMIT}
					max={BALANCE_LIMIT}
					step={BALANCE_STEP}
					onChange={(balance) => setAudio({ balance })}
					valueText={balanceText(audio.balance)}
					centered
				/>
				<RangeField
					label="Audio delay"
					value={Math.max(audio.delayMs, 0)}
					min={0}
					max={DELAY_LIMIT_MS}
					step={DELAY_STEP_MS}
					onChange={(delayMs) => setAudio({ delayMs })}
					valueText={delayText(Math.max(audio.delayMs, 0))}
					hint={
						audio.delayMs < 0
							? `Set to ${delayText(audio.delayMs)} in the TV app. A browser can only hold the sound back.`
							: "Sound ahead of the picture is set in the TV app."
					}
				/>
			</div>
			<ResetButton
				label="Reset audio"
				disabled={isAudioAtDefaults(audio)}
				onClick={() =>
					onChange({
						...settings,
						audio: DEFAULT_PLAYER_SETTINGS.audio,
					})
				}
			/>

			<div className="grid gap-4 sm:grid-cols-2 pt-2 border-t border-border">
				<RangeField
					label="Brightness"
					value={picture.brightness}
					min={-BRIGHTNESS_LIMIT}
					max={BRIGHTNESS_LIMIT}
					step={1}
					onChange={(brightness) => setPicture({ brightness })}
					valueText={signed(picture.brightness)}
					centered
				/>
				<RangeField
					label="Contrast"
					value={picture.contrast}
					min={-CONTRAST_LIMIT}
					max={CONTRAST_LIMIT}
					step={1}
					onChange={(contrast) => setPicture({ contrast })}
					valueText={signed(picture.contrast)}
					centered
				/>
				<RangeField
					label="Saturation"
					value={picture.saturation}
					min={-SATURATION_LIMIT}
					max={SATURATION_LIMIT}
					step={1}
					onChange={(saturation) => setPicture({ saturation })}
					valueText={signed(picture.saturation)}
					centered
				/>
				<Field label="Aspect and zoom">
					<SelectDropdown
						value={picture.aspect}
						options={ASPECT_OPTIONS}
						onChange={(aspect) => setPicture({ aspect })}
						ariaLabel="Aspect and zoom"
						className={dropdownClass}
					/>
				</Field>
			</div>
			<ResetButton
				label="Reset picture"
				disabled={isPictureAtDefaults(picture)}
				onClick={() =>
					onChange({
						...settings,
						picture: DEFAULT_PLAYER_SETTINGS.picture,
					})
				}
			/>

			<div className="grid gap-4 sm:grid-cols-2 pt-2 border-t border-border">
				<Field label="Music repeat">
					<SelectDropdown
						value={music.repeat}
						options={REPEAT_CHOICES}
						onChange={(repeat) => setMusic({ repeat })}
						ariaLabel="Music repeat"
						className={dropdownClass}
					/>
				</Field>
				<RangeField
					label="Music crossfade"
					value={music.crossfadeSeconds}
					min={0}
					max={CROSSFADE_MAX_SECONDS}
					step={1}
					onChange={(crossfadeSeconds) =>
						setMusic({ crossfadeSeconds })
					}
					valueText={
						music.crossfadeSeconds === 0
							? "Off"
							: `${music.crossfadeSeconds} s`
					}
				/>
			</div>
			<SwitchRow
				label="Shuffle music"
				hint="Plays albums and playlists in a random order."
				checked={music.shuffle}
				onChange={(shuffle) => setMusic({ shuffle })}
			/>
		</section>
	);
}
