"use client";

import SelectDropdown, { type SelectOption } from "@/components/SelectDropdown";
import type {
	PlaybackSession,
	PlaybackSessionRequest,
} from "@/lib/api/playback";
import type { StreamLevel } from "@/lib/playback/attachStream";
import { heightsWithin, originalWithin } from "@/lib/party/quality";
import { qualityLabel } from "@/lib/playback/labels";
import QualityDetails, { bitrateLabel, heightLabel } from "./QualityDetails";

export type HdrModeChoice = NonNullable<PlaybackSessionRequest["hdrMode"]>;

// The variants hls.js reported for an adaptive stream, the one playing and the one pinned.
export interface AdaptiveState {
	levels: StreamLevel[];
	currentLevel: number | null;
	pinnedLevel: number | null;
}

const AUTO = "auto";
const ORIGINAL = "original";
const PROFILE_HDR = "profile";

const HDR_OPTIONS: SelectOption<string>[] = [
	{ value: PROFILE_HDR, label: "As the profile sets it" },
	{
		value: "auto",
		label: "Automatic",
		description: "HDR when this screen shows it",
	},
	{ value: "alwaysSdr", label: "Standard dynamic range" },
	{
		value: "preferHdr",
		label: "Prefer HDR",
		description: "HDR whenever this browser decodes it",
	},
];

// The value of the quality dropdown for the current choice.
export function qualityValue(
	maxHeight: number | undefined,
	adaptive: AdaptiveState | null | undefined,
): string {
	if (adaptive && adaptive.levels.length > 1) {
		return adaptive.pinnedLevel === null
			? AUTO
			: `level:${adaptive.pinnedLevel}`;
	}
	return maxHeight ? `height:${maxHeight}` : ORIGINAL;
}

// Quality and HDR choices of the player settings, with what the server reports about them.
// A cap, such as a watch party's quality, leaves out every choice taller than it.
export default function QualityMenu({
	session,
	maxHeight,
	hdrMode,
	adaptive,
	capHeight = null,
	fieldClass,
	onQualityChange,
	onLevelChange,
	onHdrModeChange,
}: {
	session: PlaybackSession;
	maxHeight: number | undefined;
	hdrMode: HdrModeChoice | undefined;
	adaptive?: AdaptiveState | null;
	capHeight?: number | null;
	fieldClass: string;
	onQualityChange: (maxHeight: number | null) => void;
	onLevelChange?: (index: number) => void;
	onHdrModeChange?: (mode: HdrModeChoice | null) => void;
}) {
	const sourceHeight = session.video?.height ?? null;
	const options: SelectOption<string>[] = [];
	const levels = adaptive?.levels ?? [];
	if (levels.length > 1 && onLevelChange) {
		const allowed = levels.filter(
			(level) =>
				capHeight === null ||
				(level.height !== null && level.height <= capHeight),
		);
		// Automatic may pick any variant, so it shows only when none is above the cap.
		if (allowed.length === levels.length) {
			options.push({
				value: AUTO,
				label: "Automatic",
				description: "Follows the connection's speed",
			});
		}
		for (const level of [...allowed].sort(
			(first, second) => second.bitrate - first.bitrate,
		)) {
			options.push({
				value: `level:${level.index}`,
				label:
					heightLabel(level.height) ?? `Variant ${level.index + 1}`,
				description: bitrateLabel(level.bitrate) ?? undefined,
			});
		}
	}
	const ladder = options.length > 0;
	if (originalWithin(sourceHeight, capHeight)) {
		options.push({
			value: ORIGINAL,
			label: "Original",
			description: sourceHeight ? `${sourceHeight}p source` : undefined,
		});
	}
	for (const height of heightsWithin(sourceHeight, capHeight)) {
		options.push({
			value: `height:${height}`,
			label: qualityLabel(height),
			description: ladder
				? "Starts a new stream at this size"
				: undefined,
		});
	}

	const choose = (value: string) => {
		if (value === AUTO) onLevelChange?.(-1);
		else if (value.startsWith("level:"))
			onLevelChange?.(Number(value.slice("level:".length)));
		else if (value === ORIGINAL) onQualityChange(null);
		else onQualityChange(Number(value.slice("height:".length)));
	};

	const hdrSource = session.video?.hdrType && session.video.hdrType !== "SDR";

	return (
		<div className="space-y-2">
			<SelectDropdown<string>
				value={qualityValue(
					// A height at or above the source plays the source as it is.
					maxHeight &&
						sourceHeight !== null &&
						maxHeight >= sourceHeight
						? undefined
						: maxHeight,
					adaptive,
				)}
				options={options}
				onChange={choose}
				ariaLabel="Quality"
				className={fieldClass}
			/>
			{hdrSource && onHdrModeChange && (
				<SelectDropdown<string>
					value={hdrMode ?? PROFILE_HDR}
					options={HDR_OPTIONS}
					onChange={(value) =>
						onHdrModeChange(
							value === PROFILE_HDR
								? null
								: (value as HdrModeChoice),
						)
					}
					ariaLabel="HDR"
					className={fieldClass}
				/>
			)}
			{session.quality && (
				<QualityDetails
					quality={session.quality}
					levels={adaptive?.levels}
					currentLevel={adaptive?.currentLevel}
					pinned={adaptive?.pinnedLevel !== null}
				/>
			)}
		</div>
	);
}
