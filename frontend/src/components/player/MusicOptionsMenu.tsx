"use client";

import { useEffect, useRef, useState } from "react";
import {
	Moon,
	Repeat,
	Repeat1,
	Shuffle,
	SlidersHorizontal,
	X,
} from "lucide-react";
import SelectDropdown, { type SelectOption } from "@/components/SelectDropdown";
import { useModalDismiss } from "@/hooks/useModalDismiss";
import {
	CROSSFADE_MAX_SECONDS,
	type RepeatMode,
} from "@/lib/api/playerSettings";
import { PLAYBACK_SPEEDS, speedLabel } from "@/lib/playback/labels";
import { SLEEP_MINUTES, sleepLabel } from "@/lib/playback/sleepTimer";
import { useMusicOptions, type MusicOptionsValue } from "./musicOptions";
import RangeField from "./RangeField";
import { SegmentedChoice, SwitchItem } from "./menuParts";

const FIELD_CLASS =
	"w-full flex items-center justify-between gap-2 px-3 py-2 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm text-left cursor-pointer disabled:opacity-50";

export const REPEAT_OPTIONS: Array<{ value: RepeatMode; label: string }> = [
	{ value: "off", label: "Off" },
	{ value: "all", label: "All" },
	{ value: "one", label: "One" },
];

const SPEED_OPTIONS: SelectOption<number>[] = PLAYBACK_SPEEDS.map((speed) => ({
	value: speed,
	label: speedLabel(speed),
}));

const SLEEP_OPTIONS: SelectOption<string>[] = [
	{ value: "off", label: "Off" },
	...SLEEP_MINUTES.map((minutes) => ({
		value: String(minutes),
		label:
			minutes % 60 !== 0
				? `In ${minutes} minutes`
				: minutes === 60
					? "In 1 hour"
					: `In ${minutes / 60} hours`,
	})),
	{ value: "track", label: "At the end of this track" },
];

// The icon of a repeat mode: one arrow loop for all, with a one inside for one track.
export function RepeatIcon({
	repeat,
	className,
}: {
	repeat: RepeatMode;
	className?: string;
}) {
	return repeat === "one" ? (
		<Repeat1 className={className} />
	) : (
		<Repeat className={className} />
	);
}

export function nextRepeat(repeat: RepeatMode): RepeatMode {
	return repeat === "off" ? "all" : repeat === "all" ? "one" : "off";
}

// True when any music option differs from its default, for the options button's colour.
export function musicOptionsActive(options: MusicOptionsValue): boolean {
	return (
		options.repeat !== "off" ||
		options.shuffle ||
		options.crossfadeSeconds > 0 ||
		options.rate !== 1 ||
		options.sleepTimer !== null
	);
}

// The music bar's options: shuffle, repeat, crossfade, speed and the sleep timer. It opens
// above the bar and fits a phone screen.
export default function MusicOptionsMenu({
	options,
	onClose,
	bottomOffset,
}: {
	options: MusicOptionsValue;
	onClose: () => void;
	// Distance of the menu's bottom edge from the window's bottom, as a CSS length.
	bottomOffset: string;
}) {
	const backdrop = useModalDismiss({ onClose, closeOnOutsideClick: true });
	const closeRef = useRef<HTMLButtonElement>(null);
	useEffect(() => closeRef.current?.focus(), []);
	const sleepValue =
		options.sleepTimer === null
			? "off"
			: options.sleepTimer.kind === "item"
				? "track"
				: String(options.sleepTimer.minutes);
	const sleepLeft =
		options.sleepTimer === null
			? null
			: options.sleepTimer.kind === "item"
				? "Ends with this track"
				: sleepLabel(options.sleepSecondsLeft);
	return (
		<div className="fixed inset-0 z-50" {...backdrop}>
			<div
				role="dialog"
				aria-label="Music options"
				className="absolute right-4 bg-card text-card-foreground border border-border rounded-xl shadow-2xl p-1.5 overflow-y-auto"
				style={{
					bottom: bottomOffset,
					width: 300,
					maxWidth: "calc(100vw - 32px)",
					maxHeight: `calc(100vh - ${bottomOffset} - 16px)`,
				}}
			>
				<div className="flex items-center justify-between px-3 py-2">
					<h2 className="text-sm font-semibold">Music options</h2>
					<button
						ref={closeRef}
						type="button"
						onClick={onClose}
						className="p-1 rounded hover:bg-muted transition cursor-pointer"
						aria-label="Close music options"
					>
						<X className="w-4 h-4" />
					</button>
				</div>
				<SwitchItem
					icon={Shuffle}
					label="Shuffle"
					detail="Stays on for the next queues too"
					checked={options.shuffle}
					onChange={options.setShuffle}
					inMenu={false}
				/>
				<SegmentedChoice
					label="Repeat"
					value={options.repeat}
					options={REPEAT_OPTIONS}
					onChange={options.setRepeat}
					inMenu={false}
				/>
				<div className="px-3 py-1">
					<RangeField
						label="Crossfade"
						value={options.crossfadeSeconds}
						min={0}
						max={CROSSFADE_MAX_SECONDS}
						step={1}
						onChange={options.setCrossfadeSeconds}
						valueText={
							options.crossfadeSeconds === 0
								? "Off"
								: `${options.crossfadeSeconds} s`
						}
					/>
				</div>
				<div className="px-3 py-1.5 space-y-1.5">
					<p className="text-sm">Speed</p>
					<SelectDropdown
						value={options.rate}
						options={SPEED_OPTIONS}
						onChange={options.setRate}
						ariaLabel="Music speed"
						className={FIELD_CLASS}
					/>
				</div>
				<div className="px-3 py-1.5 space-y-1.5">
					<p className="text-sm flex items-center gap-2">
						<Moon className="w-4 h-4 text-muted-foreground" />
						Sleep timer
						{sleepLeft && (
							<span className="ml-auto text-xs text-primary">
								{sleepLeft}
							</span>
						)}
					</p>
					<SelectDropdown
						value={sleepValue}
						options={SLEEP_OPTIONS}
						onChange={(value) => {
							if (value === "track")
								options.chooseSleepAtTrackEnd();
							else
								options.chooseSleepMinutes(
									value === "off" ? null : Number(value),
								);
						}}
						ariaLabel="Music sleep timer"
						className={FIELD_CLASS}
					/>
				</div>
				{options.saveError && (
					<p
						role="alert"
						className="px-3 py-1 text-xs text-destructive"
					>
						{options.saveError}
					</p>
				)}
			</div>
		</div>
	);
}

const ROW_BUTTON_CLASS =
	"p-2 rounded-full hover:bg-muted transition cursor-pointer";

// Shuffle, repeat and the options menu as a row of buttons, for the now playing view. On a
// phone the music bar has no room for them, so this is where they are there.
export function MusicOptionsRow({
	focusClass = "",
	bottomOffset,
}: {
	// Extra classes for the buttons, such as the focus ring of Watch mode.
	focusClass?: string;
	bottomOffset: string;
}) {
	const options = useMusicOptions();
	const [open, setOpen] = useState(false);
	return (
		<div className="flex items-center justify-center gap-2">
			<button
				type="button"
				onClick={() => options.setShuffle(!options.shuffle)}
				className={`${focusClass}${ROW_BUTTON_CLASS} ${options.shuffle ? "text-primary" : ""}`}
				aria-label="Shuffle"
				aria-pressed={options.shuffle}
				title={options.shuffle ? "Shuffle is on" : "Shuffle"}
			>
				<Shuffle className="w-5 h-5" />
			</button>
			<button
				type="button"
				onClick={() => options.setRepeat(nextRepeat(options.repeat))}
				className={`${focusClass}${ROW_BUTTON_CLASS} ${options.repeat !== "off" ? "text-primary" : ""}`}
				aria-label={`Repeat, ${options.repeat}`}
				title={
					REPEAT_OPTIONS.find(
						(option) => option.value === options.repeat,
					)?.label
				}
			>
				<RepeatIcon repeat={options.repeat} className="w-5 h-5" />
			</button>
			<button
				type="button"
				onClick={() => setOpen((value) => !value)}
				className={`${focusClass}${ROW_BUTTON_CLASS} ${musicOptionsActive(options) ? "text-primary" : ""}`}
				aria-label="Music options"
				aria-haspopup="dialog"
				aria-expanded={open}
				title="Shuffle, repeat, crossfade, speed and sleep timer"
			>
				<SlidersHorizontal className="w-5 h-5" />
			</button>
			{options.sleepTimer && (
				<span className="flex items-center gap-1 text-xs text-primary">
					<Moon className="w-4 h-4" />
					{options.sleepTimer.kind === "item"
						? "End of track"
						: sleepLabel(options.sleepSecondsLeft)}
				</span>
			)}
			{open && (
				<MusicOptionsMenu
					options={options}
					onClose={() => setOpen(false)}
					bottomOffset={bottomOffset}
				/>
			)}
		</div>
	);
}
