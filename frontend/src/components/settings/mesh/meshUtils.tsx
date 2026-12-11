import { useRef, useState, type ReactNode } from "react";
import { ChevronDown, ChevronRight, Save } from "lucide-react";
import type { LucideIcon } from "lucide-react";
import SelectDropdown from "@/components/SelectDropdown";
import { formatKilobytes } from "@/lib/format";
import { apiErrorMessage } from "@/lib/apiError";
import type { MeshOverview } from "@/types/mesh";

export const MESH_QUERY_KEY = ["mesh"];

// How often the open Mesh section asks the backend for node, member and activity changes.
export const MESH_REFRESH_MS = 10000;

// How often the reputation, hints and share preview lists refresh, which the backend computes
// over many records. They also refresh when the window regains focus.
export const MESH_SLOW_REFRESH_MS = 60000;

// How often the health and global mesh views refresh while the page is visible.
export const MESH_STATUS_REFRESH_MS = 30000;

export const inputClass =
	"w-full px-3 py-2 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm";

export const cardClass =
	"bg-card text-card-foreground border-border border rounded-lg p-4 shadow-sm space-y-4";

export const smallButtonClass =
	"flex items-center gap-1 px-2 py-1 text-xs rounded bg-muted hover:bg-muted/80 transition cursor-pointer disabled:opacity-50";

export const primaryButtonClass =
	"flex items-center gap-2 px-4 py-2 bg-primary text-primary-foreground rounded-lg hover:opacity-90 disabled:opacity-50 transition cursor-pointer";

// Reads the API error detail as display text, or undefined when the response has none.
export function errorDetail(error: unknown): string | undefined {
	return apiErrorMessage(error, "") || undefined;
}

// The mesh_settings column a record kind's share or use switch sets, from the backend's
// switch list, or null when the kind has no such side.
export function switchColumn(
	switches: { kind: string; share: string | null; use: string | null }[],
	kind: string,
	side: "share" | "use",
): string | null {
	return switches.find((entry) => entry.kind === kind)?.[side] ?? null;
}

// Slider stops from the backend's min to its max with the ladder values between them, and a
// null stop at the far end.
export function boundedStops(
	ladder: number[],
	bounds: { min: number; max: number },
): (number | null)[] {
	const inside = ladder.filter(
		(value) => value > bounds.min && value < bounds.max,
	);
	return [bounds.min, ...inside, bounds.max, null];
}

// The track and knob of a switch. The element that holds it carries role="switch".
export function SwitchTrack({
	checked,
	disabled = false,
}: {
	checked: boolean;
	disabled?: boolean;
}) {
	return (
		<span
			className={`relative inline-flex h-6 w-11 flex-shrink-0 items-center rounded-full transition-colors ${
				checked ? "bg-primary" : "bg-muted"
			} ${disabled ? "opacity-50" : ""}`}
		>
			<span
				className={`inline-block h-4 w-4 transform rounded-full bg-white transition-transform ${
					checked ? "translate-x-6" : "translate-x-1"
				}`}
			/>
		</span>
	);
}

// The states every mesh status badge shows.
export type MeshStatus = "off" | "waiting" | "active" | "paused";

const STATUS_LABELS: Record<MeshStatus, string> = {
	off: "Off",
	waiting: "Waiting",
	active: "Active",
	paused: "Paused",
};

const STATUS_CLASSES: Record<MeshStatus, string> = {
	off: "bg-muted text-muted-foreground",
	waiting: "bg-yellow-500/20 text-yellow-500",
	active: "bg-primary/20 text-primary",
	paused: "bg-yellow-500/20 text-yellow-500",
};

// A badge colored by its state. label replaces the state's own word with a specific one,
// such as Joining or Seeding, and title adds a longer explanation on hover.
export function StatusBadge({
	status,
	title,
	label,
}: {
	status: MeshStatus;
	title?: string;
	label?: string;
}) {
	return (
		<span
			title={title}
			className={`px-2 py-0.5 rounded-full text-xs whitespace-nowrap ${STATUS_CLASSES[status]}`}
		>
			{label ?? STATUS_LABELS[status]}
		</span>
	);
}

// A collapsed Details link that shows the longer explanation, caps and notes when opened.
export function DetailsToggle({
	children,
	label = "Details",
}: {
	children: ReactNode;
	label?: string;
}) {
	const [open, setOpen] = useState(false);
	const Chevron = open ? ChevronDown : ChevronRight;
	return (
		<div>
			<button
				type="button"
				aria-expanded={open}
				onClick={() => setOpen(!open)}
				className="flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground transition cursor-pointer"
			>
				<Chevron className="w-3 h-3" />
				{label}
			</button>
			{open && (
				<div className="text-xs text-muted-foreground space-y-2 mt-2">
					{children}
				</div>
			)}
		</div>
	);
}

// One switch in the shared row style, with its name, one plain sentence, optional controls
// below it and a Details expander for the longer explanation.
export function SwitchRow({
	checked,
	disabled = false,
	onToggle,
	icon: Icon,
	label,
	summary,
	details,
	children,
	labelClassName = "text-sm font-medium",
}: {
	checked: boolean;
	disabled?: boolean;
	onToggle: () => void;
	icon?: LucideIcon;
	label: string;
	summary: ReactNode;
	details?: ReactNode;
	children?: ReactNode;
	labelClassName?: string;
}) {
	return (
		<div className="p-3 bg-muted/50 rounded-lg space-y-2">
			<button
				type="button"
				role="switch"
				aria-checked={checked}
				disabled={disabled}
				onClick={onToggle}
				className="w-full text-left flex items-center justify-between gap-4 cursor-pointer disabled:opacity-50"
			>
				<div className="min-w-0">
					<div
						className={`flex items-center gap-2 ${labelClassName}`}
					>
						{Icon && (
							<Icon className="w-4 h-4 text-muted-foreground" />
						)}
						{label}
					</div>
					<div className="text-xs text-muted-foreground mt-0.5">
						{summary}
					</div>
				</div>
				<SwitchTrack checked={checked} />
			</button>
			{children}
			{details && <DetailsToggle>{details}</DetailsToggle>}
		</div>
	);
}

// The title row of a mesh card, with its icon, an optional status badge and one intro line.
export function CardHeader({
	icon: Icon,
	title,
	intro,
	status,
	statusTitle,
	action,
}: {
	icon: LucideIcon;
	title: string;
	intro?: ReactNode;
	status?: MeshStatus;
	statusTitle?: string;
	action?: ReactNode;
}) {
	return (
		<div className="flex flex-wrap items-start justify-between gap-4">
			<div className="min-w-0">
				<div className="flex items-center gap-2">
					<Icon className="w-4 h-4 text-primary" />
					<h3 className="font-semibold">{title}</h3>
					{status && (
						<StatusBadge status={status} title={statusTitle} />
					)}
				</div>
				{intro && (
					<p className="text-xs text-muted-foreground mt-1">
						{intro}
					</p>
				)}
			</div>
			{action}
		</div>
	);
}

export interface SpacePreset {
	label: string;
	// In the field's own unit, kilobytes or megabytes.
	value: number;
	summary: string;
}

// Disk space as Small, Medium and Large presets with a Custom choice. Values are in unit,
// KB or MB, the unit the setting is stored in. Custom takes a number within min and max.
// With largerUnit, Custom also takes the next unit up, such as GB for a setting in MB, and
// rounds what is typed there to a whole number of unit.
export function SpacePresetPicker({
	value,
	unit,
	presets,
	min,
	max,
	disabled = false,
	largerUnit = false,
	onSave,
}: {
	value: number;
	unit: "KB" | "MB";
	presets: SpacePreset[];
	min: number;
	max: number;
	disabled?: boolean;
	largerUnit?: boolean;
	onSave: (value: number) => void;
}) {
	const toKilobytes = (amount: number) =>
		unit === "MB" ? amount * 1024 : amount;
	const bigUnit = unit === "MB" ? "GB" : "MB";
	const matched = presets.find((preset) => preset.value === value);
	// Null while no custom value is being typed.
	const [customDraft, setCustomDraft] = useState<string | null>(null);
	// The unit Custom is typed in, the stored unit or the next one up.
	const [customUnit, setCustomUnit] = useState<string>(
		largerUnit && value >= 1024 && value % 1024 === 0 ? bigUnit : unit,
	);
	const factor = customUnit === unit ? 1 : 1024;
	const inUnit = (amount: number) => String(+(amount / factor).toFixed(2));
	const customOpen = customDraft !== null || !matched;
	const customText = customDraft ?? inUnit(value);
	const typed = Number(customText);
	const customNumber = Math.round(typed * factor);
	const customValid =
		customText.trim() !== "" &&
		Number.isFinite(typed) &&
		(factor === 1 ? Number.isInteger(typed) : true) &&
		customNumber >= min &&
		customNumber <= max;
	const changeUnit = (next: string) => {
		const base = customValid ? customNumber : value;
		const nextFactor = next === unit ? 1 : 1024;
		setCustomUnit(next);
		setCustomDraft(String(+(base / nextFactor).toFixed(2)));
	};

	const tileClass = (selected: boolean) =>
		`p-3 rounded-lg border text-left transition cursor-pointer disabled:opacity-50 ${
			selected
				? "border-primary bg-primary/10"
				: "border-border bg-muted/50 hover:bg-muted"
		}`;

	return (
		<div className="space-y-2">
			<div
				role="radiogroup"
				className="grid grid-cols-2 md:grid-cols-4 gap-2"
			>
				{presets.map((preset) => {
					const selected = !customOpen && preset.value === value;
					return (
						<button
							key={preset.label}
							type="button"
							role="radio"
							aria-checked={selected}
							disabled={disabled}
							onClick={() => {
								setCustomDraft(null);
								if (preset.value !== value)
									onSave(preset.value);
							}}
							className={tileClass(selected)}
						>
							<div className="text-sm font-medium">
								{preset.label}
							</div>
							<div className="text-xs text-primary">
								{formatKilobytes(toKilobytes(preset.value))}
							</div>
							<div className="text-xs text-muted-foreground mt-1">
								{preset.summary}
							</div>
						</button>
					);
				})}
				<button
					type="button"
					role="radio"
					aria-checked={customOpen}
					disabled={disabled}
					onClick={() => setCustomDraft(inUnit(value))}
					className={tileClass(customOpen)}
				>
					<div className="text-sm font-medium">Custom</div>
					<div className="text-xs text-primary">
						{matched && !customOpen
							? "Any size"
							: formatKilobytes(toKilobytes(value))}
					</div>
					<div className="text-xs text-muted-foreground mt-1">
						From {formatKilobytes(toKilobytes(min))} to{" "}
						{formatKilobytes(toKilobytes(max))}.
					</div>
				</button>
			</div>
			{customOpen && (
				<div className="flex flex-wrap items-center gap-2">
					<input
						type="number"
						min={min / factor}
						max={max / factor}
						step={factor === 1 ? "1" : "0.1"}
						value={customText}
						disabled={disabled}
						aria-label={`Custom size in ${customUnit}`}
						onChange={(e) => setCustomDraft(e.target.value)}
						className={`w-32 ${inputClass}`}
					/>
					{largerUnit ? (
						<SelectDropdown<string>
							value={customUnit}
							ariaLabel="Custom size unit"
							disabled={disabled}
							options={[
								{ value: unit, label: unit },
								{ value: bigUnit, label: bigUnit },
							]}
							onChange={changeUnit}
							className="w-24 flex items-center justify-between gap-2 px-3 py-2 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm text-left cursor-pointer disabled:opacity-50"
						/>
					) : (
						<span className="text-sm text-muted-foreground">
							{unit}
						</span>
					)}
					<button
						type="button"
						className={smallButtonClass}
						disabled={
							disabled ||
							!customValid ||
							customDraft === null ||
							customNumber === value
						}
						onClick={() => {
							onSave(customNumber);
							setCustomDraft(null);
						}}
					>
						<Save className="w-3 h-3" />
						Save
					</button>
					{customDraft !== null && matched && (
						<button
							type="button"
							className={smallButtonClass}
							onClick={() => setCustomDraft(null)}
						>
							Cancel
						</button>
					)}
					{!customValid && (
						<span className="text-xs text-yellow-500">
							{largerUnit
								? `Enter ${formatKilobytes(toKilobytes(min))} to ${formatKilobytes(toKilobytes(max))}`
								: `Enter ${min} to ${max} ${unit}`}
						</span>
					)}
				</div>
			)}
		</div>
	);
}

// A drag bar over a fixed list of stops, for scales that are not linear. A null stop stands
// for the far end, such as Unlimited, and a null value sits on it. A value between stops sits
// on the nearest one and keeps its own text until the bar moves. onChange runs on every move,
// onRelease once the pointer or key is let go, with the stop reached.
export function StopSlider({
	stops,
	value,
	format,
	endLabel,
	ariaLabel,
	disabled = false,
	onChange,
	onRelease,
}: {
	stops: (number | null)[];
	value: number | null;
	format: (stop: number | null) => string;
	endLabel: string;
	ariaLabel: string;
	disabled?: boolean;
	onChange?: (stop: number | null) => void;
	onRelease?: (stop: number | null) => void;
}) {
	const nearest = () => {
		if (value === null) {
			const end = stops.indexOf(null);
			return end >= 0 ? end : stops.length - 1;
		}
		let best = 0;
		stops.forEach((stop, index) => {
			const current = stops[best];
			if (
				stop !== null &&
				(current === null ||
					Math.abs(stop - value) < Math.abs(current - value))
			)
				best = index;
		});
		return best;
	};
	// The stop last reached by a move, read when the bar is let go.
	const moved = useRef<number | null | undefined>(undefined);
	const release = () => {
		if (moved.current === undefined) return;
		const stop = moved.current;
		moved.current = undefined;
		onRelease?.(stop);
	};

	return (
		<div className="flex items-center gap-3">
			<div className="flex-1 min-w-0 space-y-1">
				<input
					type="range"
					min={0}
					max={stops.length - 1}
					step={1}
					value={nearest()}
					disabled={disabled}
					aria-label={ariaLabel}
					aria-valuetext={format(value)}
					onChange={(e) => {
						const stop = stops[Number(e.target.value)];
						moved.current = stop;
						onChange?.(stop);
					}}
					onPointerUp={release}
					onKeyUp={release}
					onBlur={release}
					className="w-full accent-primary cursor-pointer disabled:opacity-50"
				/>
				<div className="flex justify-between text-xs text-muted-foreground">
					<span>{format(stops[0])}</span>
					<span>{endLabel}</span>
				</div>
			</div>
			<span className="w-32 text-right text-sm shrink-0">
				{format(value)}
			</span>
		</div>
	);
}

export interface MeshPortProblem {
	title: string;
	text: string;
}

// What stops this instance from taking part in a mesh until the mesh port works, or null when
// nothing does. A VPN that forwards ports automatically supplies one, so only a manual setup
// needs a port entered. A set port must be reachable from outside, since other nodes connect
// to it.
export function meshPortProblem(
	overview: MeshOverview,
): MeshPortProblem | null {
	const { port } = overview;
	if (!port.configured) {
		if (port.mode === "automatic") return null;
		return {
			title: "Set the mesh port first",
			text: "The mesh needs a forwarded port before this instance can join. Enter it here, then try again.",
		};
	}
	switch (port.state) {
		case "not_forwarded":
		case "blocked":
			return {
				title: "The mesh port isn't reachable",
				text:
					port.error ??
					"Other nodes can't connect to this instance until the port is reachable.",
			};
		case "checking":
			return {
				title: "The mesh port is still being checked",
				text: "Kinora tests the port from outside within a minute of saving it. Try again once it shows Reachable.",
			};
		default:
			return null;
	}
}
