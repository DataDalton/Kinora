"use client";

import { useEffect, useRef, useState } from "react";
import { Check, Delete, Loader2, X } from "lucide-react";
import { useModalDismiss } from "@/hooks/useModalDismiss";

import { PIN_MAX_LENGTH, PIN_MIN_LENGTH } from "./pinLength";

const KEYS = ["1", "2", "3", "4", "5", "6", "7", "8", "9"];

interface PinPadProps {
	title: string;
	subtitle?: string;
	error?: string | null;
	busy?: boolean;
	onSubmit: (pin: string) => void;
	onCancel: () => void;
}

// A numeric PIN entry dialog. Works with a pointer, the number keys of a keyboard, and
// arrow keys plus Enter on a remote. Backspace removes the last digit.
export default function PinPad({
	title,
	subtitle,
	error,
	busy = false,
	onSubmit,
	onCancel,
}: PinPadProps) {
	const [pin, setPin] = useState("");
	const firstKeyRef = useRef<HTMLButtonElement>(null);
	const backdropProps = useModalDismiss({
		onClose: onCancel,
		closeOnOutsideClick: true,
		disabled: busy,
	});

	const pinRef = useRef(pin);
	const submitRef = useRef(onSubmit);
	useEffect(() => {
		pinRef.current = pin;
		submitRef.current = onSubmit;
	});

	useEffect(() => {
		firstKeyRef.current?.focus();
	}, []);

	const canSubmit = pin.length >= PIN_MIN_LENGTH && !busy;

	const append = (digit: string) => {
		if (busy) return;
		setPin((value) =>
			value.length < PIN_MAX_LENGTH ? value + digit : value,
		);
	};
	const removeLast = () => {
		if (busy) return;
		setPin((value) => value.slice(0, -1));
	};
	// The digits clear on submit, so a refused PIN starts the next try empty.
	const submit = () => {
		if (pinRef.current.length < PIN_MIN_LENGTH || busy) return;
		submitRef.current(pinRef.current);
		setPin("");
	};

	// Number keys type digits wherever focus is inside the dialog. The listener sits on
	// the document so it runs before the page level arrow key handler.
	useEffect(() => {
		const handleKeyDown = (event: KeyboardEvent) => {
			if (event.altKey || event.ctrlKey || event.metaKey) return;
			if (/^[0-9]$/.test(event.key)) {
				event.preventDefault();
				append(event.key);
			} else if (event.key === "Backspace") {
				event.preventDefault();
				removeLast();
			} else if (
				event.key === "Enter" &&
				!(document.activeElement instanceof HTMLButtonElement)
			) {
				event.preventDefault();
				submit();
			}
		};
		document.addEventListener("keydown", handleKeyDown);
		return () => document.removeEventListener("keydown", handleKeyDown);
	});

	const keyClass =
		"flex items-center justify-center rounded-xl bg-muted text-foreground text-2xl font-semibold hover:bg-accent transition cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed";
	const keyStyle = { height: 64 };

	return (
		<div
			className="fixed inset-0 backdrop-blur-sm bg-background/80 z-[60] flex items-center justify-center p-4"
			{...backdropProps}
		>
			<div
				role="dialog"
				aria-modal="true"
				aria-label={title}
				className="bg-card text-card-foreground border border-border rounded-2xl shadow-2xl p-6 w-full"
				style={{ maxWidth: 360 }}
			>
				<div className="flex items-start justify-between gap-3 mb-4">
					<div className="min-w-0">
						<h2 className="text-xl font-bold">{title}</h2>
						{subtitle && (
							<p className="text-sm text-muted-foreground">
								{subtitle}
							</p>
						)}
					</div>
					<button
						type="button"
						onClick={onCancel}
						disabled={busy}
						className="p-2 rounded-lg hover:bg-accent transition cursor-pointer"
						aria-label="Cancel"
					>
						<X className="w-5 h-5" />
					</button>
				</div>

				<div
					className="flex items-center justify-center gap-3 mb-2"
					style={{ minHeight: 28 }}
					aria-live="polite"
					aria-label={`${pin.length} digits entered`}
				>
					{Array.from({
						length: Math.max(PIN_MIN_LENGTH, pin.length),
					}).map((_, index) => (
						<span
							key={index}
							data-testid="pin-dot"
							data-filled={index < pin.length}
							className={`w-4 h-4 rounded-full border-2 ${
								index < pin.length
									? "bg-primary border-primary"
									: "border-border"
							}`}
						/>
					))}
				</div>
				<p
					className="text-sm text-destructive text-center mb-3"
					style={{ minHeight: 20 }}
					role={error ? "alert" : undefined}
				>
					{error ?? ""}
				</p>

				<div className="grid grid-cols-3 gap-3">
					{KEYS.map((digit, index) => (
						<button
							key={digit}
							ref={index === 0 ? firstKeyRef : undefined}
							type="button"
							onClick={() => append(digit)}
							disabled={busy}
							className={keyClass}
							style={keyStyle}
						>
							{digit}
						</button>
					))}
					<button
						type="button"
						onClick={removeLast}
						disabled={busy || pin.length === 0}
						className={keyClass}
						style={keyStyle}
						aria-label="Delete last digit"
					>
						<Delete className="w-6 h-6" />
					</button>
					<button
						type="button"
						onClick={() => append("0")}
						disabled={busy}
						className={keyClass}
						style={keyStyle}
					>
						0
					</button>
					<button
						type="button"
						onClick={submit}
						disabled={!canSubmit}
						className="flex items-center justify-center rounded-xl bg-primary text-primary-foreground hover:opacity-90 transition cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
						style={keyStyle}
						aria-label="Enter PIN"
					>
						{busy ? (
							<Loader2 className="w-6 h-6 animate-spin" />
						) : (
							<Check className="w-6 h-6" />
						)}
					</button>
				</div>
			</div>
		</div>
	);
}
