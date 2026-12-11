"use client";

import { useState, type ReactNode } from "react";
import SelectDropdown from "@/components/SelectDropdown";

// A labelled on and off switch, the same as the player settings use.
export function PartySwitch({
	checked,
	onChange,
	label,
	description,
	disabled = false,
}: {
	checked: boolean;
	onChange: (checked: boolean) => void;
	label: string;
	description?: string;
	disabled?: boolean;
}) {
	return (
		<button
			type="button"
			role="switch"
			aria-checked={checked}
			disabled={disabled}
			onClick={() => onChange(!checked)}
			className="w-full flex items-center justify-between gap-3 text-sm text-left cursor-pointer disabled:opacity-50"
		>
			<span className="min-w-0">
				<span className="block">{label}</span>
				{description && (
					<span className="block text-xs text-muted-foreground">
						{description}
					</span>
				)}
			</span>
			<span
				className={`relative inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-colors ${
					checked ? "bg-primary" : "bg-muted"
				}`}
			>
				<span
					className={`inline-block h-4 w-4 transform rounded-full bg-white transition-transform ${
						checked ? "translate-x-6" : "translate-x-1"
					}`}
				/>
			</span>
		</button>
	);
}

export function PartySection({
	title,
	icon,
	children,
}: {
	title: string;
	icon?: ReactNode;
	children: ReactNode;
}) {
	return (
		<div className="space-y-2">
			<p className="flex items-center gap-2 text-xs font-medium text-muted-foreground uppercase tracking-wider">
				{icon}
				{title}
			</p>
			{children}
		</div>
	);
}

export const PARTY_FIELD_CLASS =
	"w-full flex items-center justify-between gap-2 px-3 py-2 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm text-left cursor-pointer disabled:opacity-50";

export const PARTY_INPUT_CLASS =
	"w-full px-3 py-2 rounded-lg bg-background border border-border focus:border-primary/50 focus:outline-none text-sm";

// A PIN field that only takes digits.
export function PinInput({
	value,
	onChange,
	placeholder = "4 to 8 digits",
	autoFocus = false,
	label,
}: {
	value: string;
	onChange: (value: string) => void;
	placeholder?: string;
	autoFocus?: boolean;
	label: string;
}) {
	return (
		<input
			type="password"
			inputMode="numeric"
			autoComplete="off"
			maxLength={8}
			value={value}
			autoFocus={autoFocus}
			aria-label={label}
			placeholder={placeholder}
			onChange={(event) =>
				onChange(event.target.value.replace(/\D/g, "").slice(0, 8))
			}
			className={PARTY_INPUT_CLASS}
		/>
	);
}

export function isValidPin(pin: string): boolean {
	return /^\d{4,8}$/.test(pin);
}

// Copies text and shows "Copied" on the button for a moment.
export function useCopied(): [boolean, (text: string) => void] {
	const [copied, setCopied] = useState(false);
	const copy = (text: string) => {
		void navigator.clipboard?.writeText(text).then(
			() => {
				setCopied(true);
				window.setTimeout(() => setCopied(false), 1500);
			},
			() => {},
		);
	};
	return [copied, copy];
}

const END_ON_LEAVE = "end";
const KEEP_ON_LEAVE = "keep";

const WHEN_I_LEAVE_OPTIONS = [
	{ value: END_ON_LEAVE, label: "End the party" },
	{ value: KEEP_ON_LEAVE, label: "Keep it running" },
];

// What happens to the party once the host's player has been gone a short while.
export function WhenILeaveDropdown({
	endWhenHostLeaves,
	onChange,
	disabled = false,
}: {
	endWhenHostLeaves: boolean;
	onChange: (endWhenHostLeaves: boolean) => void;
	disabled?: boolean;
}) {
	return (
		<SelectDropdown
			value={endWhenHostLeaves ? END_ON_LEAVE : KEEP_ON_LEAVE}
			options={WHEN_I_LEAVE_OPTIONS}
			onChange={(value) => onChange(value === END_ON_LEAVE)}
			ariaLabel="When I leave"
			className={PARTY_FIELD_CLASS}
			disabled={disabled}
		/>
	);
}

// The dropdown value for a party with no guest limit, sent to the server as null.
export const NO_GUEST_LIMIT = -1;

export function guestCountLabel(count: number): string {
	if (count === NO_GUEST_LIMIT) return "Any number of guests";
	return count === 1 ? "1 guest" : `${count} guests`;
}

export const GUEST_COUNT_OPTIONS = [NO_GUEST_LIMIT, 1, 2, 4, 8, 12, 20, 50].map(
	(count) => ({ value: count, label: guestCountLabel(count) }),
);

export function guestLimitFromChoice(choice: number): number | null {
	return choice === NO_GUEST_LIMIT ? null : choice;
}

// The time of day of an ISO timestamp, such as when someone joined.
export function formatTimeOfDay(iso: string | null): string | null {
	if (!iso) return null;
	const date = new Date(iso);
	if (Number.isNaN(date.getTime())) return null;
	return date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}
