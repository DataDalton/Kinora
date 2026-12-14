"use client";

import {
	useEffect,
	useRef,
	useState,
	type KeyboardEvent,
	type ReactNode,
} from "react";
import {
	AlertCircle,
	AudioWaveform,
	Captions,
	Check,
	Clock,
	Loader2,
	Minus,
	Plus,
	RotateCcw,
	Search,
	X,
} from "lucide-react";
import SelectDropdown, { type SelectOption } from "@/components/SelectDropdown";
import { useModalDismiss } from "@/hooks/useModalDismiss";
import type {
	PlaybackAudioTrack,
	PlaybackSubtitleTrack,
	SessionMediaType,
} from "@/lib/api/playback";
import { audioTrackDetail, audioTrackName } from "@/lib/playback/labels";
import type {
	SubtitleBackground,
	SubtitlePosition,
	SubtitleSize,
	SubtitleStyle,
	SubtitleSyncJob,
} from "@/lib/api/subtitles";
import {
	clampOffset,
	formatOffset,
	OFFSET_LIMIT_MS,
	OFFSET_STEP_MS,
} from "@/lib/playback/subtitles/offset";
import MeshOffsetHint from "./MeshOffsetHint";
import {
	cuePreviewBottomShare,
	cuePreviewStyle,
	SUBTITLE_BACKGROUND_LABELS,
	SUBTITLE_COLORS,
	SUBTITLE_POSITION_LABELS,
	SUBTITLE_SIZE_LABELS,
} from "@/lib/playback/subtitles/style";
import {
	groupTrackNames,
	groupTracksByLanguage,
	renderModeFor,
	subtitleFormatName,
	trackBadges,
	vttUrlOf,
} from "@/lib/playback/subtitles/tracks";
import SubtitleSearchPanel, { searchLanguageCode } from "./SubtitleSearchPanel";
import SubtitleShapeControls from "./SubtitleShapeControls";

const FIELD_CLASS =
	"w-full flex items-center justify-between gap-2 px-3 py-2 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm text-left cursor-pointer disabled:opacity-50";

const ACTION_CLASS =
	"w-full flex items-center gap-2 px-3 py-2 rounded-lg bg-muted hover:bg-muted/80 text-sm font-medium transition cursor-pointer disabled:opacity-50";

const STEP_CLASS =
	"flex items-center justify-center gap-1 px-2 py-1.5 rounded-lg bg-muted hover:bg-muted/80 text-sm font-medium font-mono transition cursor-pointer disabled:opacity-50";

const SIZE_OPTIONS = (Object.keys(SUBTITLE_SIZE_LABELS) as SubtitleSize[]).map(
	(value) => ({ value, label: SUBTITLE_SIZE_LABELS[value] }),
);
const BACKGROUND_OPTIONS = (
	Object.keys(SUBTITLE_BACKGROUND_LABELS) as SubtitleBackground[]
).map((value) => ({ value, label: SUBTITLE_BACKGROUND_LABELS[value] }));
const POSITION_OPTIONS: SelectOption<SubtitlePosition>[] = (
	Object.keys(SUBTITLE_POSITION_LABELS) as SubtitlePosition[]
).map((value) => ({ value, label: SUBTITLE_POSITION_LABELS[value] }));

const FOCUSABLE =
	'button:not([disabled]), input:not([disabled]), [tabindex]:not([tabindex="-1"])';

// Tracks or languages past which a track list offers a filter field.
const MANY_TRACKS = 8;
const MANY_LANGUAGES = 4;

// The large and small steps of the delay buttons.
const DELAY_COARSE_MS = 500;

// The style preview sizes its sample line as if the picture were this tall, so each size
// choice reads at a size close to a typical window.
const PREVIEW_REFERENCE_HEIGHT = 520;

export type SubtitleTab = "audio" | "subtitles" | "second" | "style" | "sync";

const TABS: Array<{
	id: SubtitleTab;
	label: string;
	// The full name where the visible label is shortened.
	fullLabel?: string;
}> = [
	{ id: "audio", label: "Audio" },
	{ id: "subtitles", label: "Subtitles" },
	{
		id: "second",
		label: "Second",
		fullLabel: "Second subtitle",
	},
	{ id: "style", label: "Style" },
	{ id: "sync", label: "Sync" },
];

export interface SubtitleMenuProps {
	// An extra lists its own tracks only. Online search belongs to library items.
	mediaType: SessionMediaType;
	mediaId: number;
	// The live playback session, which gains downloaded tracks with their stream links.
	playSessionId: string | null;
	tracks: PlaybackSubtitleTrack[];
	// The track shown as selected, including one the server draws into the video.
	selectedIndex: number | null;
	onSelect: (index: number | null) => void;
	onClose: () => void;
	// False while the menu fades out after closing, so Escape and outside clicks pass to the player.
	open?: boolean;
	onTrackAdded: (track: PlaybackSubtitleTrack) => void;
	// The language searched first, from the showing track or the profile.
	preferredLanguage: string | null;
	syncJob: SubtitleSyncJob | null;
	syncError: string | null;
	onSync: (trackIndex: number) => void;
	offsetMs: number;
	onOffsetChange: (offsetMs: number) => void;
	offsetError: string | null;
	style: SubtitleStyle;
	onStyleChange: (style: SubtitleStyle) => void;
	styleSaving: boolean;
	styleError: string | null;
	rendererError: string | null;
	// The second subtitle shown along the top, and its change. The tab is left out without it.
	secondSubtitleIndex?: number | null;
	onSecondSubtitleChange?: (index: number | null) => void;
	// The audio tracks and their change. The Audio tab is left out without them.
	audioTracks?: PlaybackAudioTrack[];
	selectedAudioIndex?: number | null;
	onAudioChange?: (index: number) => void;
	// The tab shown when the panel opens.
	initialTab?: SubtitleTab;
}

function Section({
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

function TrackOption({
	label,
	badges,
	format,
	detail = null,
	selected,
	onSelect,
	disabled = false,
}: {
	label: string;
	badges: string[];
	format: string | null;
	// A small line under the name, such as an audio track's channels and codec.
	detail?: string | null;
	selected: boolean;
	onSelect: () => void;
	disabled?: boolean;
}) {
	return (
		<button
			type="button"
			role="radio"
			aria-checked={selected}
			onClick={onSelect}
			disabled={disabled}
			data-selected={selected ? "" : undefined}
			className={`w-full flex items-start gap-2 px-3 py-2 rounded-lg text-sm text-left transition cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed ${
				selected ? "bg-primary/20" : "hover:bg-muted"
			}`}
		>
			<span className="w-4 h-4 shrink-0 mt-0.5">
				{selected && <Check className="w-4 h-4 text-primary" />}
			</span>
			<span className="flex-1 min-w-0">
				<span className="flex items-center gap-2">
					<span className="flex-1 min-w-0 truncate font-medium">
						{label}
					</span>
					{format && (
						<span className="shrink-0 px-1.5 py-0.5 rounded border border-border text-xs text-muted-foreground font-mono">
							{format}
						</span>
					)}
				</span>
				{detail && (
					<span className="block mt-0.5 text-xs text-muted-foreground truncate">
						{detail}
					</span>
				)}
				{badges.length > 0 && (
					<span className="flex flex-wrap gap-1.5 mt-1">
						{badges.map((badge) => (
							<span
								key={badge}
								className="px-1.5 py-0.5 rounded bg-muted text-xs text-muted-foreground"
							>
								{badge}
							</span>
						))}
					</span>
				)}
			</span>
		</button>
	);
}

// A sample line in the chosen style on a neutral dark box, sized as on a typical window.
function StylePreview({ style }: { style: SubtitleStyle }) {
	const cue = cuePreviewStyle(style, PREVIEW_REFERENCE_HEIGHT);
	const freeHeight = typeof style.positionPercent === "number";
	return (
		<div
			className="flex flex-col items-center justify-end w-full rounded-lg border border-border px-3 text-center"
			style={{
				minHeight: 128,
				paddingTop: 16,
				paddingBottom: freeHeight
					? Math.round(
							cuePreviewBottomShare(
								style.position,
								style.positionPercent,
							) * 128,
						)
					: style.position === "raised"
						? 40
						: 14,
				background:
					"linear-gradient(180deg, #2a2f3a 0%, #1b1f27 55%, #12151b 100%)",
				transition: "padding-bottom 200ms ease-out",
			}}
			data-testid="subtitle-style-preview"
			aria-label="Subtitle preview"
			role="img"
		>
			<span
				style={{
					...cue,
					padding: "0.05em 0.3em",
					whiteSpace: "pre-line",
				}}
			>
				{"Subtitles will look\nlike this"}
			</span>
		</div>
	);
}

interface NamedGroup {
	language: string;
	label: string;
	entries: Array<{ track: PlaybackSubtitleTrack; name: string }>;
}

// A subtitle track list grouped by language, with a filter field when the list is long. The
// subtitle and second subtitle tabs both use it, so they look and work the same.
function TrackList({
	label,
	groups,
	manyTracks,
	filter,
	onFilterChange,
	selectedIndex,
	onSelect,
	disabledReason,
}: {
	label: string;
	groups: NamedGroup[];
	manyTracks: boolean;
	filter: string;
	onFilterChange: (filter: string) => void;
	selectedIndex: number | null;
	onSelect: (index: number | null) => void;
	// Why a track can't be picked here, shown as its badge, or null where it can.
	disabledReason?: (track: PlaybackSubtitleTrack) => string | null;
}) {
	const filterText = filter.trim().toLowerCase();
	const shownGroups = filterText
		? groups
				.map((group) => ({
					...group,
					entries: group.label.toLowerCase().includes(filterText)
						? group.entries
						: group.entries.filter((entry) =>
								entry.name.toLowerCase().includes(filterText),
							),
				}))
				.filter((group) => group.entries.length > 0)
		: groups;
	return (
		<div className="space-y-3">
			{manyTracks && (
				<div className="relative">
					<Search
						className="absolute w-4 h-4 text-muted-foreground pointer-events-none"
						style={{ left: 12, top: "50%", marginTop: -8 }}
					/>
					<input
						type="text"
						value={filter}
						onChange={(event) => onFilterChange(event.target.value)}
						placeholder="Find a language or track"
						aria-label="Find a language or track"
						className="w-full px-3 py-2 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm"
						style={{ paddingLeft: 36, paddingRight: 36 }}
					/>
					{filter && (
						<button
							type="button"
							onClick={() => onFilterChange("")}
							className="absolute p-1 rounded hover:bg-muted transition cursor-pointer"
							style={{ right: 8, top: "50%", marginTop: -12 }}
							aria-label="Clear the filter"
						>
							<X className="w-4 h-4" />
						</button>
					)}
				</div>
			)}
			<div role="radiogroup" aria-label={label} className="space-y-3">
				<TrackOption
					label="Off"
					badges={[]}
					format={null}
					selected={selectedIndex === null}
					onSelect={() => onSelect(null)}
				/>
				{shownGroups.map((group) => (
					<div
						key={group.language || "other"}
						className="space-y-1"
						data-language-group={group.language || "other"}
					>
						<p className="flex items-center justify-between gap-2 px-3 text-xs font-medium text-muted-foreground uppercase tracking-wider">
							<span>{group.label}</span>
							<span className="tabular-nums">
								{group.entries.length}
							</span>
						</p>
						{group.entries.map(({ track, name }) => {
							const reason = disabledReason?.(track) ?? null;
							return (
								<TrackOption
									key={track.index}
									label={name}
									badges={
										reason
											? [reason, ...trackBadges(track)]
											: trackBadges(track)
									}
									format={subtitleFormatName(track)}
									selected={selectedIndex === track.index}
									onSelect={() => onSelect(track.index)}
									disabled={reason !== null}
								/>
							);
						})}
					</div>
				))}
				{filterText && shownGroups.length === 0 && (
					<p className="px-3 text-sm text-muted-foreground">
						No track matches “{filter.trim()}”.
					</p>
				)}
			</div>
		</div>
	);
}

// The player's audio and subtitle panel, in tabs. Audio lists the audio tracks. Subtitles
// lists the tracks by language with online search. Second subtitle picks a track along the
// top from the same list. Style holds the profile's text style with a live preview. Sync
// holds the delay of the showing track and the match to the audio.
export default function SubtitleMenu({
	mediaType,
	mediaId,
	playSessionId,
	tracks,
	selectedIndex,
	onSelect,
	onClose,
	open = true,
	onTrackAdded,
	preferredLanguage,
	syncJob,
	syncError,
	onSync,
	offsetMs,
	onOffsetChange,
	offsetError,
	style,
	onStyleChange,
	styleSaving,
	styleError,
	rendererError,
	secondSubtitleIndex = null,
	onSecondSubtitleChange,
	audioTracks,
	selectedAudioIndex = null,
	onAudioChange,
	initialTab = "subtitles",
}: SubtitleMenuProps) {
	const backdrop = useModalDismiss({
		onClose,
		closeOnOutsideClick: true,
		isOpen: open,
	});
	const [tab, setTab] = useState<SubtitleTab>(initialTab);
	const [searching, setSearching] = useState(false);
	const [filter, setFilter] = useState("");
	const dialogRef = useRef<HTMLDivElement>(null);
	// The numeric field keeps its own text while typing, so "-" or "0." stay editable.
	const [offsetText, setOffsetText] = useState<string | null>(null);

	const selectedTrack =
		selectedIndex === null
			? null
			: (tracks.find((track) => track.index === selectedIndex) ?? null);
	const selectedMode = selectedTrack ? renderModeFor(selectedTrack) : null;
	const canAdjust = selectedMode !== null && selectedMode !== "burn";
	const canSync = selectedMode === "vtt";
	const syncRunning = syncJob?.state === "running";
	const groups = groupTracksByLanguage(tracks);
	const manyTracks =
		tracks.length > MANY_TRACKS || groups.length > MANY_LANGUAGES;
	const namedGroups: NamedGroup[] = groups.map((group) => {
		const names = groupTrackNames(group.tracks);
		return {
			...group,
			entries: group.tracks.map((track, position) => ({
				track,
				name: names[position],
			})),
		};
	});

	// Any text track other than the main subtitle can show along the top. The others stay
	// listed, greyed out with the reason, so both lists match.
	const secondReason = (track: PlaybackSubtitleTrack) =>
		track.index === selectedIndex
			? "Main subtitle"
			: vttUrlOf(track) === null
				? "Can't show at the top"
				: null;
	const secondValue =
		secondSubtitleIndex !== null &&
		tracks.some(
			(track) =>
				track.index === secondSubtitleIndex &&
				secondReason(track) === null,
		)
			? secondSubtitleIndex
			: null;
	const hasAudio = !!audioTracks && audioTracks.length > 0 && !!onAudioChange;
	const tabs = TABS.filter(
		(entry) =>
			(entry.id !== "second" || onSecondSubtitleChange) &&
			(entry.id !== "audio" || hasAudio),
	);

	// Focus starts on the selected track so a remote's arrow keys begin there. Other tabs
	// start on their first control.
	useEffect(() => {
		const dialog = dialogRef.current;
		if (!dialog) return;
		const panel = dialog.querySelector<HTMLElement>(
			"[data-subtitle-panel]",
		);
		const target =
			panel?.querySelector<HTMLElement>("[data-selected]") ??
			panel?.querySelector<HTMLElement>(FOCUSABLE) ??
			dialog.querySelector<HTMLElement>(FOCUSABLE);
		target?.focus();
	}, [tab, searching]);

	// Up and down move between the panel's controls for TV remotes and keyboards. Left and
	// right on a tab move between tabs. Sliders, text fields and dropdown buttons keep their
	// own arrow keys.
	const moveFocus = (event: KeyboardEvent<HTMLDivElement>) => {
		const target = event.target as HTMLElement;
		if (target.getAttribute("role") === "tab") {
			if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
				const position = tabs.findIndex((entry) => entry.id === tab);
				const next =
					tabs[
						(position +
							(event.key === "ArrowRight" ? 1 : -1) +
							tabs.length) %
							tabs.length
					];
				event.preventDefault();
				setTab(next.id);
				window.requestAnimationFrame(() =>
					dialogRef.current
						?.querySelector<HTMLElement>(`#subtitle-tab-${next.id}`)
						?.focus(),
				);
				return;
			}
		}
		if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
		if (target.getAttribute("aria-haspopup") === "listbox") return;
		if (target instanceof HTMLInputElement && target.type === "range")
			return;
		const dialog = dialogRef.current;
		if (!dialog) return;
		const items = [...dialog.querySelectorAll<HTMLElement>(FOCUSABLE)];
		const position = items.indexOf(target);
		const next = items[position + (event.key === "ArrowDown" ? 1 : -1)];
		if (next) {
			event.preventDefault();
			next.focus();
		}
	};

	const commitOffsetText = () => {
		if (offsetText === null) return;
		const seconds = Number(offsetText.replace(",", "."));
		if (Number.isFinite(seconds))
			onOffsetChange(clampOffset(seconds * 1000));
		setOffsetText(null);
	};
	const stepOffset = (deltaMs: number) =>
		onOffsetChange(clampOffset(offsetMs + deltaMs));

	const audioPanel = hasAudio ? (
		<div role="radiogroup" aria-label="Audio track" className="space-y-1">
			{audioTracks.map((track, position) => {
				const name = audioTrackName(track, position);
				return (
					<TrackOption
						key={track.index}
						label={name}
						detail={audioTrackDetail(track, name) || null}
						badges={track.default ? ["Default"] : []}
						format={null}
						selected={
							(selectedAudioIndex ?? audioTracks[0].index) ===
							track.index
						}
						onSelect={() => onAudioChange(track.index)}
					/>
				);
			})}
		</div>
	) : null;

	const tracksPanel = (
		<div className="space-y-3">
			<TrackList
				label="Subtitle track"
				groups={namedGroups}
				manyTracks={manyTracks}
				filter={filter}
				onFilterChange={setFilter}
				selectedIndex={selectedIndex}
				onSelect={onSelect}
			/>
			{rendererError && (
				<p
					role="alert"
					className="flex items-start gap-2 text-sm text-destructive"
				>
					<AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
					{rendererError}
				</p>
			)}
			{mediaType !== "extra" && (
				<div className="pt-3 border-t border-border">
					<button
						type="button"
						onClick={() => setSearching(true)}
						className={ACTION_CLASS}
					>
						<Search className="w-4 h-4" />
						Search online
					</button>
				</div>
			)}
		</div>
	);

	const stylePanel = (
		<div className="space-y-4">
			<StylePreview style={style} />
			<div className="grid grid-cols-2 gap-2">
				<SelectDropdown
					value={style.size}
					options={SIZE_OPTIONS}
					onChange={(size) => onStyleChange({ ...style, size })}
					ariaLabel="Subtitle size"
					className={FIELD_CLASS}
				/>
				<SelectDropdown
					value={style.position}
					options={POSITION_OPTIONS}
					onChange={(position) =>
						onStyleChange({ ...style, position })
					}
					ariaLabel="Subtitle position"
					className={FIELD_CLASS}
				/>
			</div>
			<SelectDropdown
				value={style.background}
				options={BACKGROUND_OPTIONS}
				onChange={(background) =>
					onStyleChange({ ...style, background })
				}
				ariaLabel="Subtitle background"
				className={FIELD_CLASS}
			/>
			<SubtitleShapeControls
				style={style}
				onChange={onStyleChange}
				dropdownClass={FIELD_CLASS}
			/>
			<div
				role="radiogroup"
				aria-label="Subtitle color"
				className="flex flex-wrap gap-2"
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
								onStyleChange({ ...style, color: color.value })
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
									style={{ color: "#000" }}
								/>
							)}
						</button>
					);
				})}
			</div>
			<p className="text-xs text-muted-foreground flex items-center gap-2">
				{styleSaving && <Loader2 className="w-3 h-3 animate-spin" />}
				Applies to text subtitles and saves to this profile. Styled and
				picture subtitles keep the look of the file.
			</p>
			{styleError && (
				<p role="alert" className="text-sm text-destructive">
					{styleError}
				</p>
			)}
		</div>
	);

	const syncPanel = (
		<div className="space-y-4">
			<Section icon={<Clock className="w-3 h-3" />} label="Delay">
				<div className="flex items-center justify-center py-1">
					<span
						className="text-2xl font-semibold font-mono tabular-nums"
						aria-live="polite"
						data-testid="subtitle-delay-readout"
					>
						{formatOffset(offsetMs)}
					</span>
				</div>
				<div className="grid grid-cols-5 gap-1.5">
					<button
						type="button"
						onClick={() => stepOffset(-DELAY_COARSE_MS)}
						disabled={!canAdjust}
						className={STEP_CLASS}
						aria-label="Show subtitles 0.5 seconds earlier"
						title="0.5 s earlier"
					>
						<Minus className="w-3 h-3" />
						0.5
					</button>
					<button
						type="button"
						onClick={() => stepOffset(-OFFSET_STEP_MS)}
						disabled={!canAdjust}
						className={STEP_CLASS}
						aria-label="Show subtitles 0.05 seconds earlier"
						title="0.05 s earlier ([)"
					>
						<Minus className="w-3 h-3" />
						0.05
					</button>
					<button
						type="button"
						onClick={() => onOffsetChange(0)}
						disabled={!canAdjust || offsetMs === 0}
						className={STEP_CLASS}
						aria-label="Reset the delay"
						title="Reset"
					>
						<RotateCcw className="w-4 h-4" />
					</button>
					<button
						type="button"
						onClick={() => stepOffset(OFFSET_STEP_MS)}
						disabled={!canAdjust}
						className={STEP_CLASS}
						aria-label="Show subtitles 0.05 seconds later"
						title="0.05 s later (])"
					>
						<Plus className="w-3 h-3" />
						0.05
					</button>
					<button
						type="button"
						onClick={() => stepOffset(DELAY_COARSE_MS)}
						disabled={!canAdjust}
						className={STEP_CLASS}
						aria-label="Show subtitles 0.5 seconds later"
						title="0.5 s later"
					>
						<Plus className="w-3 h-3" />
						0.5
					</button>
				</div>
				<div className="flex items-center gap-2">
					<input
						type="range"
						min={-OFFSET_LIMIT_MS}
						max={OFFSET_LIMIT_MS}
						step={OFFSET_STEP_MS}
						value={offsetMs}
						disabled={!canAdjust}
						onChange={(event) =>
							onOffsetChange(Number(event.target.value))
						}
						aria-label="Subtitle delay"
						aria-valuetext={formatOffset(offsetMs)}
						className="flex-1 min-w-0 h-1.5 bg-muted rounded-full appearance-none cursor-pointer disabled:opacity-50 [&::-webkit-slider-thumb]:appearance-none [&::-webkit-slider-thumb]:w-3 [&::-webkit-slider-thumb]:h-3 [&::-webkit-slider-thumb]:bg-primary [&::-webkit-slider-thumb]:rounded-full [&::-webkit-slider-thumb]:cursor-pointer [&::-moz-range-thumb]:w-3 [&::-moz-range-thumb]:h-3 [&::-moz-range-thumb]:bg-primary [&::-moz-range-thumb]:rounded-full [&::-moz-range-thumb]:border-0 [&::-moz-range-thumb]:cursor-pointer"
					/>
					<input
						type="number"
						min={-OFFSET_LIMIT_MS / 1000}
						max={OFFSET_LIMIT_MS / 1000}
						step={OFFSET_STEP_MS / 1000}
						value={offsetText ?? (offsetMs / 1000).toFixed(2)}
						disabled={!canAdjust}
						onChange={(event) => setOffsetText(event.target.value)}
						onBlur={commitOffsetText}
						onKeyDown={(event) => {
							if (event.key === "Enter") commitOffsetText();
						}}
						aria-label="Subtitle delay in seconds"
						className="w-20 px-2 py-1 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm text-right font-mono disabled:opacity-50"
					/>
					<span className="text-sm text-muted-foreground">s</span>
				</div>
				<p className="text-xs text-muted-foreground">
					{canAdjust
						? "Positive values show the subtitles later. Saved for this profile and file. Keys [ and ] change it while watching."
						: "Pick a subtitle track to change its timing."}
				</p>
				{canAdjust && (
					<MeshOffsetHint
						playSessionId={playSessionId}
						track={selectedTrack}
						offsetMs={offsetMs}
						onApply={onOffsetChange}
					/>
				)}
				{offsetError && (
					<p role="alert" className="text-sm text-destructive">
						{offsetError}
					</p>
				)}
			</Section>
			<Section
				icon={<AudioWaveform className="w-3 h-3" />}
				label="Match to the audio"
			>
				<button
					type="button"
					onClick={() => selectedTrack && onSync(selectedTrack.index)}
					disabled={!canSync || syncRunning}
					className={ACTION_CLASS}
					title={
						canSync ? undefined : "Pick a text subtitle to sync it"
					}
				>
					{syncRunning ? (
						<Loader2 className="w-4 h-4 animate-spin" />
					) : (
						<AudioWaveform className="w-4 h-4" />
					)}
					Sync to audio
				</button>
				{syncJob && syncJob.state !== "failed" && (
					<div className="space-y-1" aria-live="polite">
						<div
							role="progressbar"
							aria-label="Sync progress"
							aria-valuemin={0}
							aria-valuemax={100}
							aria-valuenow={
								syncJob.progress === null
									? undefined
									: Math.round(syncJob.progress * 100)
							}
							className="w-full h-1.5 rounded-full bg-muted overflow-hidden"
						>
							<div
								className={`h-full bg-primary transition-all ${
									syncJob.progress === null
										? "animate-pulse"
										: ""
								}`}
								style={{
									width: `${Math.round((syncJob.progress ?? 1) * 100)}%`,
								}}
							/>
						</div>
						<p className="text-xs text-muted-foreground">
							{syncJob.state === "done"
								? "Synced. The new track is showing."
								: syncJob.progress === null
									? "Matching the subtitles to the audio"
									: `Matching the subtitles to the audio, ${Math.round(syncJob.progress * 100)}%`}
						</p>
					</div>
				)}
				{(syncError || syncJob?.state === "failed") && (
					<p role="alert" className="text-sm text-destructive">
						{syncError ??
							syncJob?.error ??
							"The sync did not finish."}
					</p>
				)}
			</Section>
		</div>
	);

	const secondPanel = onSecondSubtitleChange ? (
		<div className="space-y-3">
			<p className="text-xs text-muted-foreground">
				Shows a second text subtitle along the top, for language
				learners.
			</p>
			<TrackList
				label="Second subtitle"
				groups={namedGroups}
				manyTracks={manyTracks}
				filter={filter}
				onFilterChange={setFilter}
				selectedIndex={secondValue}
				onSelect={onSecondSubtitleChange}
				disabledReason={secondReason}
			/>
		</div>
	) : null;

	return (
		<div className="absolute inset-0" {...backdrop}>
			<div
				ref={dialogRef}
				role="dialog"
				aria-label="Audio and subtitles"
				onKeyDown={moveFocus}
				className="absolute right-4 max-w-[85vw] bg-card text-card-foreground border border-border rounded-xl shadow-2xl flex flex-col overflow-hidden"
				style={{
					bottom: "var(--player-menu-bottom, 96px)",
					width: "clamp(340px, 28vw, 500px)",
					// About two thirds of the player, and never taller than the space above
					// the control bar. The header and tabs stay put while the list scrolls.
					maxHeight:
						"min(64%, calc(100% - var(--player-menu-bottom, 96px) - 24px))",
				}}
			>
				{searching && mediaType !== "extra" ? (
					<div className="p-4 overflow-y-auto" data-subtitle-panel>
						<SubtitleSearchPanel
							mediaType={mediaType}
							mediaId={mediaId}
							playSessionId={playSessionId}
							initialLanguage={searchLanguageCode(
								preferredLanguage,
							)}
							onBack={() => setSearching(false)}
							onDownloaded={onTrackAdded}
						/>
					</div>
				) : (
					<>
						<div className="px-4 pt-4 pb-3 space-y-3 border-b border-border">
							<div className="flex items-center justify-between">
								<h2 className="font-semibold flex items-center gap-2">
									<Captions className="w-4 h-4" />
									Audio and subtitles
								</h2>
								<button
									type="button"
									onClick={onClose}
									className="p-1 rounded hover:bg-muted transition cursor-pointer"
									aria-label="Close audio and subtitles"
								>
									<X className="w-4 h-4" />
								</button>
							</div>
							<div
								role="tablist"
								aria-label="Audio and subtitle settings"
								className="flex gap-1 p-1 rounded-lg bg-muted"
							>
								{tabs.map((entry) => {
									const selected = entry.id === tab;
									return (
										<button
											key={entry.id}
											id={`subtitle-tab-${entry.id}`}
											type="button"
											role="tab"
											aria-selected={selected}
											aria-label={entry.fullLabel}
											title={entry.fullLabel}
											aria-controls="subtitle-tab-panel"
											tabIndex={selected ? 0 : -1}
											onClick={() => setTab(entry.id)}
											className={`flex items-center justify-center px-1.5 py-1.5 rounded-md text-xs font-medium whitespace-nowrap transition cursor-pointer ${
												selected
													? "bg-card text-foreground shadow"
													: "text-muted-foreground hover:text-foreground"
											}`}
											// Each tab is as wide as its label and shares the spare width.
											style={{ flex: "1 1 auto" }}
										>
											{entry.label}
										</button>
									);
								})}
							</div>
						</div>
						<div
							id="subtitle-tab-panel"
							role="tabpanel"
							aria-labelledby={`subtitle-tab-${tab}`}
							className="flex-1 overflow-y-auto p-4"
							style={{ minHeight: 0 }}
							data-subtitle-panel
						>
							{tab === "audio" && audioPanel}
							{tab === "subtitles" && tracksPanel}
							{tab === "style" && stylePanel}
							{tab === "sync" && syncPanel}
							{tab === "second" && secondPanel}
						</div>
					</>
				)}
			</div>
		</div>
	);
}
