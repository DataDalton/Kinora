"use client";

import type { ReactNode } from "react";
import { ChevronLeft, Info, RotateCcw, type LucideIcon } from "lucide-react";

// Pieces shared by the player's menus and their pages, so every page has the same rows,
// switches and touch targets.

export const ITEM_CLASS =
	"w-full flex items-center gap-3 px-3 py-2 rounded-lg text-sm text-left transition cursor-pointer hover:bg-muted focus:outline-none focus:ring-2 focus:ring-primary disabled:opacity-50";

export const SECTION_LABEL_CLASS =
	"px-3 pt-2 pb-1 text-xs font-medium text-muted-foreground uppercase tracking-wider";

// The row at the top of a page that goes back to the menu's main items.
export function MenuBackRow({
	label,
	onBack,
}: {
	label: string;
	onBack: () => void;
}) {
	return (
		<>
			<button
				type="button"
				role="menuitem"
				onClick={onBack}
				className={`${ITEM_CLASS} font-medium`}
			>
				<ChevronLeft className="w-4 h-4 shrink-0" />
				<span className="flex-1">{label}</span>
			</button>
			<div className="my-1 border-t border-border" />
		</>
	);
}

export function MenuDivider() {
	return <div className="my-1 border-t border-border" />;
}

// The on and off knob of a switch.
export function SwitchKnob({ checked }: { checked: boolean }) {
	return (
		<span
			className={`relative inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-colors ${
				checked ? "bg-primary" : "bg-muted"
			}`}
			aria-hidden="true"
		>
			<span
				className={`inline-block h-4 w-4 transform rounded-full bg-white transition-transform ${
					checked ? "translate-x-6" : "translate-x-1"
				}`}
			/>
		</span>
	);
}

// A menu row with a switch.
export function SwitchItem({
	icon: Icon,
	label,
	detail,
	checked,
	onChange,
	disabled = false,
	inMenu = true,
}: {
	icon?: LucideIcon;
	label: string;
	detail?: string | null;
	checked: boolean;
	onChange: (checked: boolean) => void;
	disabled?: boolean;
	// False inside a dialog, where the row is a plain switch.
	inMenu?: boolean;
}) {
	return (
		<button
			type="button"
			role={inMenu ? "menuitemcheckbox" : "switch"}
			aria-checked={checked}
			onClick={() => onChange(!checked)}
			disabled={disabled}
			className={ITEM_CLASS}
		>
			{Icon && (
				<Icon className="w-4 h-4 shrink-0 text-muted-foreground" />
			)}
			<span className="flex-1 min-w-0">
				<span className="block">{label}</span>
				{detail && (
					<span className="block text-xs text-muted-foreground">
						{detail}
					</span>
				)}
			</span>
			<SwitchKnob checked={checked} />
		</button>
	);
}

// A row of choices where one is picked, such as off, low, medium and high.
export function SegmentedChoice<T extends string>({
	label,
	value,
	options,
	onChange,
	columns,
	inMenu = true,
	detail,
}: {
	label: string;
	// What the setting does, shown under the label.
	detail?: string;
	value: T;
	options: Array<{ value: T; label: string }>;
	onChange: (value: T) => void;
	// Choices per line. All on one line by default.
	columns?: number;
	// False inside a dialog, where the choices are plain radio buttons.
	inMenu?: boolean;
}) {
	return (
		<div
			className="px-3 py-1.5"
			role={inMenu ? "group" : "radiogroup"}
			aria-label={label}
		>
			<p className={`text-sm ${detail ? "" : "mb-1.5"}`}>{label}</p>
			{detail && (
				<p className="text-xs text-muted-foreground mb-1.5">{detail}</p>
			)}
			<div
				className="grid gap-1 p-1 rounded-lg bg-muted"
				style={{
					gridTemplateColumns: `repeat(${columns ?? options.length}, minmax(0, 1fr))`,
				}}
			>
				{options.map((option) => {
					const selected = option.value === value;
					return (
						<button
							key={option.value}
							type="button"
							role={inMenu ? "menuitemradio" : "radio"}
							aria-checked={selected}
							onClick={() => onChange(option.value)}
							className={`px-1 py-2 rounded-md text-xs font-medium truncate transition cursor-pointer focus:outline-none focus:ring-2 focus:ring-primary ${
								selected
									? "bg-card text-foreground shadow"
									: "text-muted-foreground hover:text-foreground"
							}`}
						>
							{option.label}
						</button>
					);
				})}
			</div>
		</div>
	);
}

// A block of sliders with the menu's side padding.
export function MenuSliders({ children }: { children: ReactNode }) {
	return <div className="px-3 py-1 space-y-1">{children}</div>;
}

// The row that puts a page back to its defaults.
export function ResetItem({
	label,
	onReset,
	disabled = false,
}: {
	label: string;
	onReset: () => void;
	disabled?: boolean;
}) {
	return (
		<button
			type="button"
			role="menuitem"
			onClick={onReset}
			disabled={disabled}
			className={ITEM_CLASS}
		>
			<RotateCcw className="w-4 h-4 shrink-0 text-muted-foreground" />
			<span className="flex-1">{label}</span>
		</button>
	);
}
