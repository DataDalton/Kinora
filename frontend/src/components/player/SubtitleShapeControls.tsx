"use client";

import SelectDropdown, { type SelectOption } from "@/components/SelectDropdown";
import { Check } from "lucide-react";
import {
	SUBTITLE_BOX_OPACITY_MAX,
	SUBTITLE_HORIZONTAL_PERCENT_MAX,
	SUBTITLE_POSITION_PERCENT_MAX,
	SUBTITLE_SIZE_PERCENT_MAX,
	SUBTITLE_SIZE_PERCENT_MIN,
	type SubtitleTypeface,
	type SubtitleStyle,
} from "@/lib/api/subtitles";
import {
	boxColorOf,
	boxOpacityOf,
	horizontalPercentOf,
	SUBTITLE_BOX_COLORS,
	positionPercentOf,
	SUBTITLE_FONTS,
	sizePercentOf,
} from "@/lib/playback/subtitles/style";
import RangeField from "./RangeField";

const FONT_OPTIONS: SelectOption<SubtitleTypeface>[] = SUBTITLE_FONTS.map(
	(font) => ({ value: font.value, label: font.label }),
);

const SIZE_STEP = 5;
const OPACITY_STEP = 5;

const FOLLOW_CLASS = "text-xs text-primary hover:underline cursor-pointer";

// The font, the free size, the height, the place across and the box of text subtitles, shared by the player's style
// tab and the profile editor. Each slider follows its preset until it moves.
export default function SubtitleShapeControls({
	style,
	onChange,
	dropdownClass,
}: {
	style: SubtitleStyle;
	onChange: (style: SubtitleStyle) => void;
	dropdownClass: string;
}) {
	const size = sizePercentOf(style);
	const sizedFreely = typeof style.sizePercent === "number";
	const height = positionPercentOf(style);
	const placedFreely = typeof style.positionPercent === "number";
	const across = horizontalPercentOf(style);
	const movedAcross = typeof style.horizontalPercent === "number";
	const boxColor = boxColorOf(style);
	const boxOpacity = boxOpacityOf(style);
	return (
		<div className="space-y-3">
			<SelectDropdown
				value={style.font ?? "default"}
				options={FONT_OPTIONS}
				onChange={(font) => onChange({ ...style, font })}
				ariaLabel="Subtitle font"
				className={dropdownClass}
			/>
			<RangeField
				label="Text size"
				value={size}
				min={SUBTITLE_SIZE_PERCENT_MIN}
				max={SUBTITLE_SIZE_PERCENT_MAX}
				step={SIZE_STEP}
				onChange={(next) => onChange({ ...style, sizePercent: next })}
				valueText={`${size}%`}
				hint={
					sizedFreely
						? null
						: "Follows the size until the slider moves."
				}
			/>
			{sizedFreely && (
				<button
					type="button"
					onClick={() => onChange({ ...style, sizePercent: null })}
					className={FOLLOW_CLASS}
				>
					Follow the size again
				</button>
			)}
			<RangeField
				label="Height above the bottom"
				value={height}
				min={0}
				max={SUBTITLE_POSITION_PERCENT_MAX}
				step={1}
				onChange={(next) =>
					onChange({ ...style, positionPercent: next })
				}
				valueText={`${height}%`}
				hint={
					placedFreely
						? null
						: "Follows the position until the slider moves."
				}
			/>
			{placedFreely && (
				<button
					type="button"
					onClick={() =>
						onChange({ ...style, positionPercent: null })
					}
					className={FOLLOW_CLASS}
				>
					Follow the position again
				</button>
			)}
			<RangeField
				label="Left to right"
				value={across}
				min={0}
				max={SUBTITLE_HORIZONTAL_PERCENT_MAX}
				step={1}
				onChange={(next) =>
					onChange({ ...style, horizontalPercent: next })
				}
				valueText={movedAcross ? `${across}%` : "Centered"}
				hint="Subtitles on the picture can also be dragged into place."
			/>
			{movedAcross && (
				<button
					type="button"
					onClick={() =>
						onChange({ ...style, horizontalPercent: null })
					}
					className={FOLLOW_CLASS}
				>
					Center again
				</button>
			)}
			{style.background === "box" && (
				<>
					<div>
						<p className="text-xs text-muted-foreground mb-1.5">
							Box color
						</p>
						<div
							role="radiogroup"
							aria-label="Subtitle box color"
							className="flex flex-wrap gap-2"
						>
							{SUBTITLE_BOX_COLORS.map((color) => {
								const selected = boxColor === color.value;
								return (
									<button
										key={color.value}
										type="button"
										role="radio"
										aria-checked={selected}
										aria-label={`${color.label} box`}
										title={color.label}
										onClick={() =>
											onChange({
												...style,
												boxColor: color.value,
											})
										}
										className="w-7 h-7 rounded-full border-2 border-border flex items-center justify-center cursor-pointer"
										style={{
											backgroundColor: color.value,
											boxShadow: selected
												? "0 0 0 2px var(--color-primary)"
												: undefined,
										}}
									>
										{selected && (
											<Check
												className="w-4 h-4"
												style={{
													color: "#fff",
													mixBlendMode: "difference",
												}}
											/>
										)}
									</button>
								);
							})}
						</div>
					</div>
					<RangeField
						label="Box opacity"
						value={boxOpacity}
						min={0}
						max={SUBTITLE_BOX_OPACITY_MAX}
						step={OPACITY_STEP}
						onChange={(next) =>
							onChange({ ...style, boxOpacity: next })
						}
						valueText={`${boxOpacity}%`}
					/>
				</>
			)}
		</div>
	);
}
