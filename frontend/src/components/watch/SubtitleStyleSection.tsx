"use client";

import { Check } from "lucide-react";
import SelectDropdown, { type SelectOption } from "@/components/SelectDropdown";
import type {
	SubtitleBackground,
	SubtitlePosition,
	SubtitleSize,
	SubtitleStyle,
} from "@/lib/api/subtitles";
import {
	SUBTITLE_BACKGROUND_LABELS,
	SUBTITLE_COLORS,
	SUBTITLE_POSITION_LABELS,
	SUBTITLE_SIZE_LABELS,
} from "@/lib/playback/subtitles/style";

function optionsOf<T extends string>(
	labels: Record<T, string>,
): SelectOption<T>[] {
	return (Object.keys(labels) as T[]).map((value) => ({
		value,
		label: labels[value],
	}));
}

const SIZE_OPTIONS = optionsOf<SubtitleSize>(SUBTITLE_SIZE_LABELS);
const BACKGROUND_OPTIONS = optionsOf<SubtitleBackground>(
	SUBTITLE_BACKGROUND_LABELS,
);
const POSITION_OPTIONS = optionsOf<SubtitlePosition>(SUBTITLE_POSITION_LABELS);

// Preview text heights in pixels per size.
const PREVIEW_FONT_PX: Record<SubtitleSize, number> = {
	small: 14,
	medium: 18,
	large: 23,
	huge: 30,
};

interface SubtitleStyleSectionProps {
	style: SubtitleStyle;
	onChange: (style: SubtitleStyle) => void;
	// Classes for the dropdown buttons, matching the rest of the form.
	dropdownClass: string;
}

// The subtitle look of a profile, with a preview over a dark picture.
export default function SubtitleStyleSection({
	style,
	onChange,
	dropdownClass,
}: SubtitleStyleSectionProps) {
	return (
		<section
			className="space-y-5 p-5 rounded-xl border border-border bg-card"
			aria-label="Subtitle style"
		>
			<div>
				<p className="font-medium">Subtitle style</p>
				<p className="text-sm text-muted-foreground">
					How text subtitles look in the player. Styled and picture
					subtitles keep the look of the file.
				</p>
			</div>
			<div
				className="relative rounded-lg overflow-hidden flex justify-center"
				style={{
					height: 120,
					backgroundImage:
						"linear-gradient(135deg, #1f2937, #111827 60%, #374151)",
					alignItems: "flex-end",
					paddingBottom: style.position === "raised" ? 40 : 12,
				}}
				aria-hidden="true"
			>
				<span
					style={{
						color: style.color,
						fontSize: PREVIEW_FONT_PX[style.size],
						lineHeight: 1.25,
						padding: "2px 6px",
						backgroundColor:
							style.background === "box"
								? "rgba(0, 0, 0, 0.75)"
								: "transparent",
						textShadow:
							style.background === "shadow"
								? "0 0 4px #000, 0 0 2px #000, 1px 1px 2px #000"
								: "none",
					}}
				>
					This is how subtitles will look
				</span>
			</div>
			<div className="grid gap-4 sm:grid-cols-2">
				<div className="space-y-2">
					<p className="font-medium">Size</p>
					<SelectDropdown
						value={style.size}
						options={SIZE_OPTIONS}
						onChange={(size) => onChange({ ...style, size })}
						ariaLabel="Subtitle size"
						className={dropdownClass}
					/>
				</div>
				<div className="space-y-2">
					<p className="font-medium">Position</p>
					<SelectDropdown
						value={style.position}
						options={POSITION_OPTIONS}
						onChange={(position) =>
							onChange({ ...style, position })
						}
						ariaLabel="Subtitle position"
						className={dropdownClass}
					/>
				</div>
			</div>
			<div className="space-y-2">
				<p className="font-medium">Background</p>
				<SelectDropdown
					value={style.background}
					options={BACKGROUND_OPTIONS}
					onChange={(background) =>
						onChange({ ...style, background })
					}
					ariaLabel="Subtitle background"
					className={dropdownClass}
				/>
			</div>
			<div className="space-y-2">
				<p className="font-medium">Color</p>
				<div
					className="flex flex-wrap gap-3"
					role="radiogroup"
					aria-label="Subtitle color"
				>
					{SUBTITLE_COLORS.map((color) => {
						const selected = style.color === color.value;
						return (
							<button
								key={color.value}
								type="button"
								role="radio"
								aria-checked={selected}
								aria-label={color.label}
								title={color.label}
								onClick={() =>
									onChange({ ...style, color: color.value })
								}
								className="watch-focus flex items-center justify-center rounded-full cursor-pointer border-2 border-border"
								style={{
									width: 40,
									height: 40,
									backgroundColor: color.value,
									boxShadow: selected
										? "0 0 0 3px var(--color-background), 0 0 0 5px var(--color-foreground)"
										: undefined,
								}}
							>
								{selected && (
									<Check
										className="w-5 h-5"
										style={{ color: "#000" }}
									/>
								)}
							</button>
						);
					})}
				</div>
			</div>
		</section>
	);
}
