"use client";

import { Layers, MonitorPlay, Moon, SkipForward } from "lucide-react";
import type { ReactNode } from "react";
import SelectDropdown, { type SelectOption } from "@/components/SelectDropdown";
import { useModalDismiss } from "@/hooks/useModalDismiss";
import type { PlaybackSession } from "@/lib/api/playback";
import { SLEEP_MINUTES, type SleepTimer } from "@/lib/playback/sleepTimer";
import type { StreamRequest } from "./VideoPlayer";
import QualityMenu, {
	type AdaptiveState,
	type HdrModeChoice,
} from "./QualityMenu";

interface PlayerSettingsPanelProps {
	session: PlaybackSession;
	request: StreamRequest;
	onClose: () => void;
	onQualityChange: (maxHeight: number | null) => void;
	// The variants of an adaptive stream, with a way to pin one or go back to automatic.
	adaptive?: AdaptiveState | null;
	onLevelChange?: (index: number) => void;
	// The tallest quality offered, such as a watch party's quality. Null offers every height.
	qualityCap?: number | null;
	onHdrModeChange?: (mode: HdrModeChoice | null) => void;
	// Restarts the session on another version at the current time. Shown when the item has several.
	onVersionChange?: (fileId: number) => void;
	// Whether the next episode of this show plays on its own. Absent for items outside a show.
	showAutoplay?: boolean | null;
	onShowAutoplayChange?: (autoplay: boolean) => void;
	// The sleep timer and its choices. Absent where it is not offered.
	sleepTimer?: SleepTimer | null;
	onSleepMinutes?: (minutes: number | null) => void;
	onSleepAtEnd?: () => void;
	// The choice that ends with the item, such as "At the end of this episode".
	sleepItemLabel?: string;
	// False while the panel fades out after closing, so Escape and outside clicks pass to the player.
	open?: boolean;
}

const FIELD_CLASS =
	"w-full flex items-center justify-between gap-2 px-3 py-2 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm text-left cursor-pointer disabled:opacity-50";

function Row({
	icon,
	label,
	children,
}: {
	icon: ReactNode;
	label: string;
	children: ReactNode;
}) {
	return (
		<div className="space-y-2">
			<p className="flex items-center gap-2 text-xs font-medium text-muted-foreground uppercase tracking-wider">
				{icon}
				{label}
			</p>
			{children}
		</div>
	);
}

// Quality, version, sleep timer and autoplay choices for the video player. Audio and subtitles live in
// the Audio and subtitles panel and speed in the More menu.
export default function PlayerSettingsPanel({
	session,
	request,
	onClose,
	onQualityChange,
	adaptive = null,
	onLevelChange,
	qualityCap = null,
	onHdrModeChange,
	onVersionChange,
	showAutoplay = null,
	onShowAutoplayChange,
	sleepTimer = null,
	onSleepMinutes,
	onSleepAtEnd,
	sleepItemLabel = "At the end of this video",
	open = true,
}: PlayerSettingsPanelProps) {
	const backdrop = useModalDismiss({
		onClose,
		closeOnOutsideClick: true,
		isOpen: open,
	});

	const sleepValue =
		sleepTimer === null
			? "off"
			: sleepTimer.kind === "item"
				? "item"
				: String(sleepTimer.minutes);
	const sleepOptions: SelectOption<string>[] = [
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
		{ value: "item", label: sleepItemLabel },
	];

	return (
		<div className="absolute inset-0" {...backdrop}>
			<div
				role="dialog"
				aria-label="Playback settings"
				className="absolute right-4 w-80 max-w-[85vw] bg-card text-card-foreground border border-border rounded-xl shadow-2xl p-4 space-y-4"
				style={{
					bottom: "var(--player-menu-bottom, 96px)",
					maxHeight:
						"calc(100% - var(--player-menu-bottom, 96px) - 16px)",
					overflowY: "auto",
				}}
			>
				{session.video && (
					<Row
						icon={<MonitorPlay className="w-3 h-3" />}
						label="Quality"
					>
						<QualityMenu
							session={session}
							maxHeight={request.maxHeight}
							hdrMode={request.hdrMode}
							adaptive={adaptive}
							capHeight={qualityCap}
							fieldClass={FIELD_CLASS}
							onQualityChange={onQualityChange}
							onLevelChange={onLevelChange}
							onHdrModeChange={onHdrModeChange}
						/>
					</Row>
				)}
				{onVersionChange &&
					session.versions &&
					session.versions.length > 1 &&
					session.fileId !== undefined && (
						<Row
							icon={<Layers className="w-3 h-3" />}
							label="Version"
						>
							<SelectDropdown
								value={session.fileId}
								options={session.versions.map((version) => ({
									value: version.fileId,
									label: version.label,
								}))}
								onChange={(fileId) => {
									if (fileId !== session.fileId)
										onVersionChange(fileId);
								}}
								ariaLabel="Version"
								className={FIELD_CLASS}
							/>
						</Row>
					)}
				{onSleepMinutes && onSleepAtEnd && (
					<Row
						icon={<Moon className="w-3 h-3" />}
						label="Sleep timer"
					>
						<SelectDropdown
							value={sleepValue}
							options={sleepOptions}
							onChange={(value) => {
								if (value === "item") onSleepAtEnd();
								else
									onSleepMinutes(
										value === "off" ? null : Number(value),
									);
							}}
							ariaLabel="Sleep timer"
							className={FIELD_CLASS}
						/>
					</Row>
				)}
				{showAutoplay !== null && onShowAutoplayChange && (
					<Row
						icon={<SkipForward className="w-3 h-3" />}
						label="Episodes"
					>
						<button
							type="button"
							role="switch"
							aria-checked={showAutoplay}
							onClick={() => onShowAutoplayChange(!showAutoplay)}
							className="w-full flex items-center justify-between gap-3 text-sm text-left cursor-pointer"
						>
							<span>Autoplay next episode for this show</span>
							<span
								className={`relative inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-colors ${
									showAutoplay ? "bg-primary" : "bg-muted"
								}`}
							>
								<span
									className={`inline-block h-4 w-4 transform rounded-full bg-white transition-transform ${
										showAutoplay
											? "translate-x-6"
											: "translate-x-1"
									}`}
								/>
							</span>
						</button>
					</Row>
				)}
			</div>
		</div>
	);
}
