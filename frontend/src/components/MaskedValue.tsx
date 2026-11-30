"use client";

import { useState } from "react";
import { Eye, EyeOff } from "lucide-react";

const MASK = "••••••••••••";

// A private value, such as a password or a public IP address, shown as dots until the eye
// button reveals it. Each value is revealed separately and hides again when the page reloads.
export default function MaskedValue({
	value,
	label,
	valueClassName = "font-mono",
	buttonClassName = "p-1.5 bg-muted rounded hover:bg-muted/80 transition cursor-pointer",
	iconClassName = "w-3.5 h-3.5",
}: {
	value: string;
	// Names the value in the button's hover text, as in "Show password".
	label: string;
	valueClassName?: string;
	buttonClassName?: string;
	iconClassName?: string;
}) {
	const [revealed, setRevealed] = useState(false);
	return (
		<>
			<span className={valueClassName}>{revealed ? value : MASK}</span>
			<button
				type="button"
				onClick={() => setRevealed(!revealed)}
				className={buttonClassName}
				title={revealed ? `Hide ${label}` : `Show ${label}`}
				aria-label={revealed ? `Hide ${label}` : `Show ${label}`}
			>
				{revealed ? (
					<EyeOff className={iconClassName} />
				) : (
					<Eye className={iconClassName} />
				)}
			</button>
		</>
	);
}
