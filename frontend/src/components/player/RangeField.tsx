"use client";

import { useState } from "react";

// Height of the slider's touch area, the same as a menu row.
const HIT_HEIGHT = 32;
const TRACK_HEIGHT = 6;
const THUMB_SIZE = 14;

interface RangeFieldProps {
	label: string;
	value: number;
	min: number;
	max: number;
	step: number;
	onChange: (value: number) => void;
	// The value as the readout and screen readers say it, such as "+3 dB".
	valueText: string;
	// Fills from the middle of the track, for values that go both ways from zero.
	centered?: boolean;
	disabled?: boolean;
	// A second line under the slider.
	hint?: string | null;
}

// A labelled slider with its value. The visible track is thin while the range input over it
// covers a full row, so it is easy to hit on a phone. Arrow keys move it by one step.
export default function RangeField({
	label,
	value,
	min,
	max,
	step,
	onChange,
	valueText,
	centered = false,
	disabled = false,
	hint = null,
}: RangeFieldProps) {
	const [focusRing, setFocusRing] = useState(false);
	const span = max - min || 1;
	const percent = ((Math.min(Math.max(value, min), max) - min) / span) * 100;
	const zeroPercent = centered
		? ((Math.min(Math.max(0, min), max) - min) / span) * 100
		: 0;
	const fillLeft = Math.min(percent, zeroPercent);
	const fillWidth = Math.abs(percent - zeroPercent);
	return (
		<div className={disabled ? "opacity-50" : undefined}>
			<div className="flex items-center justify-between gap-2 text-sm">
				<span className="min-w-0 truncate">{label}</span>
				<span className="shrink-0 text-xs font-mono text-muted-foreground">
					{valueText}
				</span>
			</div>
			<div
				className="relative flex items-center rounded-full"
				style={{
					height: HIT_HEIGHT,
					boxShadow: focusRing
						? "0 0 0 2px var(--color-primary)"
						: undefined,
				}}
			>
				<div
					className="absolute left-0 right-0 rounded-full bg-muted overflow-hidden"
					style={{ height: TRACK_HEIGHT }}
				>
					<div
						className="absolute top-0 bottom-0 bg-primary"
						style={{ left: `${fillLeft}%`, width: `${fillWidth}%` }}
					/>
				</div>
				<div
					className="absolute rounded-full bg-primary shadow-lg pointer-events-none"
					style={{
						width: THUMB_SIZE,
						height: THUMB_SIZE,
						left: `calc(${percent}% - ${(percent / 100) * THUMB_SIZE}px)`,
					}}
				/>
				<input
					type="range"
					min={min}
					max={max}
					step={step}
					value={value}
					disabled={disabled}
					onChange={(event) => onChange(Number(event.target.value))}
					onFocus={(event) =>
						setFocusRing(
							event.currentTarget.matches(":focus-visible"),
						)
					}
					onBlur={() => setFocusRing(false)}
					aria-label={label}
					aria-valuetext={valueText}
					className="absolute inset-0 w-full h-full opacity-0 cursor-pointer disabled:cursor-not-allowed"
				/>
			</div>
			{hint && <p className="text-xs text-muted-foreground">{hint}</p>}
		</div>
	);
}
