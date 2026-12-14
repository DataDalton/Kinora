"use client";

import { useState } from "react";
import {
	AudioLines,
	Bookmark,
	Check,
	ChevronRight,
	Save,
	Trash2,
} from "lucide-react";
import SelectDropdown, { type SelectOption } from "@/components/SelectDropdown";
import type { PlaybackChapter } from "@/lib/api/playback";
import {
	BALANCE_LIMIT,
	BOOST_MAX,
	BOOST_MIN,
	BRIGHTNESS_LIMIT,
	BUILT_IN_EQ_PRESETS,
	CONTRAST_LIMIT,
	CUSTOM_PRESET_PREFIX,
	DELAY_LIMIT_MS,
	DELAY_STEP_MS,
	EQ_BAND_HZ,
	EQ_GAIN_LIMIT_DB,
	EQ_PRESET_LIMIT,
	EQ_PRESET_NAME_LIMIT,
	isAudioAtDefaults,
	isPictureAtDefaults,
	newPresetId,
	presetBands,
	presetIdForBands,
	SATURATION_LIMIT,
	UNSAVED_PRESET,
	type AspectMode,
	type AudioSettings,
	type DialogLevel,
	type DownmixMode,
	type EqPreset,
	type NightMode,
	type PictureSettings,
} from "@/lib/api/playerSettings";
import { ASPECT_LABELS } from "@/lib/playback/picture";
import { formatTimecode } from "@/lib/playback/time";
import RangeField from "./RangeField";
import {
	ITEM_CLASS,
	MenuBackRow,
	MenuDivider,
	MenuSliders,
	ResetItem,
	SegmentedChoice,
	SwitchItem,
} from "./menuParts";

export const DIALOG_OPTIONS: Array<{ value: DialogLevel; label: string }> = [
	{ value: "off", label: "Off" },
	{ value: "low", label: "Low" },
	{ value: "medium", label: "Medium" },
	{ value: "high", label: "High" },
];

export const NIGHT_OPTIONS: Array<{ value: NightMode; label: string }> = [
	{ value: "off", label: "Off" },
	{ value: "light", label: "Light" },
	{ value: "strong", label: "Strong" },
];

export const DOWNMIX_OPTIONS: Array<{ value: DownmixMode; label: string }> = [
	{ value: "auto", label: "Automatic" },
	{ value: "stereo", label: "Stereo" },
	{ value: "dialogStereo", label: "Dialog stereo" },
	{ value: "mono", label: "Mono" },
];

export const ASPECT_OPTIONS = (Object.keys(ASPECT_LABELS) as AspectMode[]).map(
	(value) => ({ value, label: ASPECT_LABELS[value] }),
);

export const BOOST_STEP = 5;
export const BALANCE_STEP = 5;
const EQ_STEP = 0.5;

const FIELD_CLASS =
	"w-full flex items-center justify-between gap-2 px-3 py-2 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm text-left cursor-pointer disabled:opacity-50";

function signed(value: number, digits = 0): string {
	const text = Math.abs(value).toFixed(digits);
	return value > 0 ? `+${text}` : value < 0 ? `-${text}` : text;
}

export function balanceText(balance: number): string {
	if (balance === 0) return "Center";
	return balance < 0 ? `Left ${-balance}` : `Right ${balance}`;
}

export function delayText(delayMs: number): string {
	if (delayMs === 0) return "None";
	return `${signed(delayMs / 1000, 3)
		.replace(/0+$/, "")
		.replace(/\.$/, "")} s`;
}

// The name of an equalizer preset id, such as "Voice", a saved preset's name or "Custom".
export function presetLabel(
	presetId: string,
	customPresets: EqPreset[],
): string {
	if (presetId.startsWith(CUSTOM_PRESET_PREFIX)) {
		const id = presetId.slice(CUSTOM_PRESET_PREFIX.length);
		return (
			customPresets.find((preset) => preset.id === id)?.name ?? "Custom"
		);
	}
	return (
		BUILT_IN_EQ_PRESETS.find((preset) => preset.id === presetId)?.label ??
		"Custom"
	);
}

// The short line under the Audio entry, naming the options that are on.
export function audioSummary(
	audio: AudioSettings,
	customPresets: EqPreset[],
): string | null {
	const parts: string[] = [];
	if (audio.dialog !== "off") parts.push("Clear dialog");
	if (audio.night !== "off") parts.push("Night mode");
	if (audio.leveling) parts.push("Leveling");
	if (audio.eq.bands.some((gain) => gain !== 0))
		parts.push(presetLabel(audio.eq.preset, customPresets));
	if (audio.boost !== BOOST_MIN) parts.push(`Boost ${audio.boost}%`);
	if (audio.downmix !== "auto")
		parts.push(
			DOWNMIX_OPTIONS.find((option) => option.value === audio.downmix)
				?.label ?? "",
		);
	if (audio.balance !== 0) parts.push(balanceText(audio.balance));
	if (audio.delayMs > 0) parts.push(`Delay ${delayText(audio.delayMs)}`);
	return parts.length > 0 ? parts.join(", ") : null;
}

export function pictureSummary(picture: PictureSettings): string | null {
	const parts: string[] = [];
	if (picture.brightness !== 0)
		parts.push(`Brightness ${signed(picture.brightness)}`);
	if (picture.contrast !== 0)
		parts.push(`Contrast ${signed(picture.contrast)}`);
	if (picture.saturation !== 0)
		parts.push(`Saturation ${signed(picture.saturation)}`);
	if (picture.aspect !== "fit") parts.push(ASPECT_LABELS[picture.aspect]);
	return parts.length > 0 ? parts.join(", ") : null;
}

interface RememberProps {
	remembered: boolean;
	// Null where the title cannot keep its own settings.
	onRemember: ((remember: boolean) => void) | null;
	// The word for the title, "show" for episodes and "movie" for movies.
	titleWord: string;
}

function RememberSwitch({ remembered, onRemember, titleWord }: RememberProps) {
	if (!onRemember) return null;
	return (
		<SwitchItem
			icon={Bookmark}
			label={`Remember for this ${titleWord}`}
			detail={
				remembered
					? `Audio and picture changes save to this ${titleWord} only`
					: "Changes save as this profile's default"
			}
			checked={remembered}
			onChange={onRemember}
		/>
	);
}

function ErrorLine({ error }: { error: string | null }) {
	if (!error) return null;
	return (
		<p role="alert" className="px-3 py-1 text-xs text-destructive">
			{error}
		</p>
	);
}

export interface AudioPageProps extends RememberProps {
	audio: AudioSettings;
	onChange: (audio: AudioSettings) => void;
	onReset: () => void;
	onBack: () => void;
	onEqualizer: () => void;
	eqPresets: EqPreset[];
	// Whether the playing stream's loudness is measured, so leveling can act.
	loudnessKnown: boolean;
	error: string | null;
}

// The Audio page of the player menu.
export function AudioPage({
	audio,
	onChange,
	onReset,
	onBack,
	onEqualizer,
	eqPresets,
	loudnessKnown,
	error,
	remembered,
	onRemember,
	titleWord,
}: AudioPageProps) {
	const set = (change: Partial<AudioSettings>) =>
		onChange({ ...audio, ...change });
	const eqOn = audio.eq.bands.some((gain) => gain !== 0);
	return (
		<>
			<MenuBackRow label="Audio" onBack={onBack} />
			<SegmentedChoice
				label="Clear dialog"
				detail="Makes speech louder against music and effects"
				value={audio.dialog}
				options={DIALOG_OPTIONS}
				onChange={(dialog) => set({ dialog })}
			/>
			<SegmentedChoice
				label="Night mode"
				detail="Quiets loud moments and lifts quiet ones"
				value={audio.night}
				options={NIGHT_OPTIONS}
				onChange={(night) => set({ night })}
			/>
			<SwitchItem
				label="Volume leveling"
				detail={
					loudnessKnown
						? "Plays every title at the same loudness"
						: "Starts once this title's loudness is measured"
				}
				checked={audio.leveling}
				onChange={(leveling) => set({ leveling })}
			/>
			<button
				type="button"
				role="menuitem"
				aria-haspopup="menu"
				onClick={onEqualizer}
				className={ITEM_CLASS}
			>
				<AudioLines className="w-4 h-4 shrink-0 text-muted-foreground" />
				<span className="flex-1">Equalizer</span>
				<span
					className={`text-xs ${eqOn ? "text-primary" : "text-muted-foreground"}`}
				>
					{eqOn ? presetLabel(audio.eq.preset, eqPresets) : "Off"}
				</span>
				<ChevronRight className="w-4 h-4 text-muted-foreground" />
			</button>
			<MenuSliders>
				<RangeField
					label="Volume boost"
					value={audio.boost}
					min={BOOST_MIN}
					max={BOOST_MAX}
					step={BOOST_STEP}
					onChange={(boost) => set({ boost })}
					valueText={`${audio.boost}%`}
				/>
			</MenuSliders>
			<SegmentedChoice
				label="Downmix"
				value={audio.downmix}
				options={DOWNMIX_OPTIONS}
				onChange={(downmix) => set({ downmix })}
				columns={2}
			/>
			<MenuSliders>
				<RangeField
					label="Balance"
					value={audio.balance}
					min={-BALANCE_LIMIT}
					max={BALANCE_LIMIT}
					step={BALANCE_STEP}
					onChange={(balance) => set({ balance })}
					valueText={balanceText(audio.balance)}
					centered
				/>
				<RangeField
					label="Audio delay"
					value={Math.max(audio.delayMs, 0)}
					min={0}
					max={DELAY_LIMIT_MS}
					step={DELAY_STEP_MS}
					onChange={(delayMs) => set({ delayMs })}
					valueText={delayText(Math.max(audio.delayMs, 0))}
					hint={
						audio.delayMs < 0
							? `Set to ${delayText(audio.delayMs)} in the TV app. A browser can only hold the sound back, so here sound and picture play in step.`
							: "Plays the sound later than the picture. Sound ahead of the picture is set in the TV app."
					}
				/>
			</MenuSliders>
			<MenuDivider />
			<RememberSwitch
				remembered={remembered}
				onRemember={onRemember}
				titleWord={titleWord}
			/>
			<ResetItem
				label="Reset audio"
				onReset={onReset}
				disabled={isAudioAtDefaults({
					...audio,
					keepSurroundOverArc: false,
				})}
			/>
			<ErrorLine error={error} />
		</>
	);
}

export interface EqualizerPageProps {
	audio: AudioSettings;
	onChange: (audio: AudioSettings) => void;
	onBack: () => void;
	eqPresets: EqPreset[];
	onSavePresets: (presets: EqPreset[]) => void;
	error: string | null;
}

function bandLabel(hz: number): string {
	return hz >= 1000 ? `${hz / 1000} kHz` : `${hz} Hz`;
}

// The equalizer page, with the built-in and saved presets and one slider per band.
export function EqualizerPage({
	audio,
	onChange,
	onBack,
	eqPresets,
	onSavePresets,
	error,
}: EqualizerPageProps) {
	const [name, setName] = useState("");
	const presetOptions: SelectOption<string>[] = [
		...BUILT_IN_EQ_PRESETS.map((preset) => ({
			value: preset.id,
			label: preset.label,
		})),
		...eqPresets.map((preset) => ({
			value: `${CUSTOM_PRESET_PREFIX}${preset.id}`,
			label: preset.name,
		})),
		...(audio.eq.preset === UNSAVED_PRESET
			? [{ value: UNSAVED_PRESET, label: "Custom" }]
			: []),
	];
	const choosePreset = (presetId: string) => {
		const bands = presetBands(presetId, eqPresets);
		if (bands) onChange({ ...audio, eq: { preset: presetId, bands } });
	};
	const setBand = (index: number, gain: number) => {
		const bands = audio.eq.bands.map((value, position) =>
			position === index ? gain : value,
		);
		onChange({
			...audio,
			eq: { preset: presetIdForBands(bands, eqPresets), bands },
		});
	};
	const savedId = audio.eq.preset.startsWith(CUSTOM_PRESET_PREFIX)
		? audio.eq.preset.slice(CUSTOM_PRESET_PREFIX.length)
		: null;
	const trimmed = name.trim();
	const full = eqPresets.length >= EQ_PRESET_LIMIT;
	const save = () => {
		if (!trimmed || full) return;
		const preset: EqPreset = {
			id: newPresetId(eqPresets),
			name: trimmed.slice(0, EQ_PRESET_NAME_LIMIT),
			bands: [...audio.eq.bands],
		};
		onSavePresets([...eqPresets, preset]);
		onChange({
			...audio,
			eq: {
				preset: `${CUSTOM_PRESET_PREFIX}${preset.id}`,
				bands: preset.bands,
			},
		});
		setName("");
	};
	const remove = () => {
		if (!savedId) return;
		onSavePresets(eqPresets.filter((preset) => preset.id !== savedId));
		onChange({
			...audio,
			eq: {
				preset: presetIdForBands(
					audio.eq.bands,
					eqPresets.filter((preset) => preset.id !== savedId),
				),
				bands: audio.eq.bands,
			},
		});
	};
	return (
		<>
			<MenuBackRow label="Equalizer" onBack={onBack} />
			<div className="px-3 py-1.5">
				<SelectDropdown
					value={audio.eq.preset}
					options={presetOptions}
					onChange={choosePreset}
					ariaLabel="Equalizer preset"
					className={FIELD_CLASS}
				/>
			</div>
			<MenuSliders>
				{EQ_BAND_HZ.map((hz, index) => (
					<RangeField
						key={hz}
						label={bandLabel(hz)}
						value={audio.eq.bands[index] ?? 0}
						min={-EQ_GAIN_LIMIT_DB}
						max={EQ_GAIN_LIMIT_DB}
						step={EQ_STEP}
						onChange={(gain) => setBand(index, gain)}
						valueText={`${signed(audio.eq.bands[index] ?? 0, 1)} dB`}
						centered
					/>
				))}
			</MenuSliders>
			<MenuDivider />
			<div className="px-3 py-1.5 space-y-1.5">
				<p className="text-sm">Save as a preset</p>
				<div className="flex items-center gap-2">
					<input
						type="text"
						value={name}
						maxLength={EQ_PRESET_NAME_LIMIT}
						onChange={(event) => setName(event.target.value)}
						onKeyDown={(event) => {
							if (event.key === "Enter") {
								event.preventDefault();
								save();
							}
						}}
						placeholder="Preset name"
						aria-label="Preset name"
						disabled={full}
						className="flex-1 min-w-0 px-3 py-2 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm disabled:opacity-50"
					/>
					<button
						type="button"
						role="menuitem"
						onClick={save}
						disabled={!trimmed || full}
						aria-label="Save preset"
						title="Save preset"
						className="p-2 rounded-lg bg-muted hover:bg-muted/80 transition cursor-pointer disabled:opacity-50"
					>
						<Save className="w-4 h-4" />
					</button>
				</div>
				{full && (
					<p className="text-xs text-muted-foreground">
						This profile has the most presets it can keep. Delete
						one to save another.
					</p>
				)}
			</div>
			{savedId && (
				<button
					type="button"
					role="menuitem"
					onClick={remove}
					className={ITEM_CLASS}
				>
					<Trash2 className="w-4 h-4 shrink-0 text-muted-foreground" />
					<span className="flex-1">
						Delete {presetLabel(audio.eq.preset, eqPresets)}
					</span>
				</button>
			)}
			<ResetItem
				label="Flat"
				onReset={() => choosePreset("flat")}
				disabled={audio.eq.bands.every((gain) => gain === 0)}
			/>
			<ErrorLine error={error} />
		</>
	);
}

export interface PicturePageProps extends RememberProps {
	picture: PictureSettings;
	onChange: (picture: PictureSettings) => void;
	onReset: () => void;
	onBack: () => void;
	error: string | null;
}

// The Picture page of the player menu.
export function PicturePage({
	picture,
	onChange,
	onReset,
	onBack,
	error,
	remembered,
	onRemember,
	titleWord,
}: PicturePageProps) {
	const set = (change: Partial<PictureSettings>) =>
		onChange({ ...picture, ...change });
	return (
		<>
			<MenuBackRow label="Picture" onBack={onBack} />
			<MenuSliders>
				<RangeField
					label="Brightness"
					value={picture.brightness}
					min={-BRIGHTNESS_LIMIT}
					max={BRIGHTNESS_LIMIT}
					step={1}
					onChange={(brightness) => set({ brightness })}
					valueText={signed(picture.brightness)}
					centered
				/>
				<RangeField
					label="Contrast"
					value={picture.contrast}
					min={-CONTRAST_LIMIT}
					max={CONTRAST_LIMIT}
					step={1}
					onChange={(contrast) => set({ contrast })}
					valueText={signed(picture.contrast)}
					centered
				/>
				<RangeField
					label="Saturation"
					value={picture.saturation}
					min={-SATURATION_LIMIT}
					max={SATURATION_LIMIT}
					step={1}
					onChange={(saturation) => set({ saturation })}
					valueText={signed(picture.saturation)}
					centered
				/>
			</MenuSliders>
			<SegmentedChoice
				label="Aspect and zoom"
				value={picture.aspect}
				options={ASPECT_OPTIONS}
				onChange={(aspect) => set({ aspect })}
				columns={4}
			/>
			<MenuDivider />
			<RememberSwitch
				remembered={remembered}
				onRemember={onRemember}
				titleWord={titleWord}
			/>
			<ResetItem
				label="Reset picture"
				onReset={onReset}
				disabled={isPictureAtDefaults(picture)}
			/>
			<ErrorLine error={error} />
		</>
	);
}

// The chapter list. Picking a chapter plays from its start.
export function ChaptersPage({
	chapters,
	position,
	onSeek,
	onBack,
}: {
	chapters: PlaybackChapter[];
	position: number;
	onSeek: (seconds: number) => void;
	onBack: () => void;
}) {
	return (
		<>
			<MenuBackRow label="Chapters" onBack={onBack} />
			{chapters.map((chapter, index) => {
				const current =
					position >= chapter.start &&
					(position < chapter.end || index === chapters.length - 1);
				return (
					<button
						key={`${chapter.start}-${index}`}
						type="button"
						role="menuitemradio"
						aria-checked={current}
						onClick={() => onSeek(chapter.start)}
						className={ITEM_CLASS}
					>
						<span className="w-4 h-4 shrink-0">
							{current && (
								<Check className="w-4 h-4 text-primary" />
							)}
						</span>
						<span className="flex-1 min-w-0 truncate">
							{chapter.title || `Chapter ${index + 1}`}
						</span>
						<span className="text-xs font-mono text-muted-foreground">
							{formatTimecode(chapter.start)}
						</span>
					</button>
				);
			})}
		</>
	);
}
