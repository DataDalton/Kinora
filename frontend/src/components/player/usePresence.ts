"use client";

import { useEffect, useState, type CSSProperties } from "react";

// Length of the player's fade and slide transitions.
export const FADE_MS = 200;

// Class on every faded element. The player's style block turns its transitions off when the
// system asks for reduced motion.
export const FADE_CLASS = "kinora-player-fade";

export const PLAYER_FADE_CSS = `@media (prefers-reduced-motion: reduce) {
	.${FADE_CLASS} { transition: none !important; }
}`;

/**
 * Keeps an element mounted while it fades out. mounted turns true with open and false once
 * the exit transition ends. visible turns true one frame after mounting, so the element
 * starts from its hidden style and transitions in, and false as soon as open turns false.
 */
export function usePresence(
	open: boolean,
	durationMs: number = FADE_MS,
): { mounted: boolean; visible: boolean } {
	const [mounted, setMounted] = useState(open);
	const [entered, setEntered] = useState(open);
	if (open && !mounted) setMounted(true);

	useEffect(() => {
		if (open) {
			const frame = window.requestAnimationFrame(() => setEntered(true));
			return () => window.cancelAnimationFrame(frame);
		}
		const timer = window.setTimeout(() => {
			setMounted(false);
			setEntered(false);
		}, durationMs);
		return () => window.clearTimeout(timer);
	}, [open, durationMs]);

	return { mounted: mounted || open, visible: open && entered };
}

const itself = (value: unknown): unknown => value;

/**
 * The last non-null value, so content that is fading out keeps showing what it showed
 * while it was open. keyOf names what counts as a change, for values rebuilt on every
 * render, and must return a primitive.
 */
export function useHeldValue<T>(
	value: T | null,
	keyOf: (value: T) => unknown = itself,
): T | null {
	const [held, setHeld] = useState<{ value: T; key: unknown } | null>(
		value === null ? null : { value, key: keyOf(value) },
	);
	if (value !== null) {
		const key = keyOf(value);
		if (held === null || !Object.is(held.key, key)) setHeld({ value, key });
	}
	return value ?? held?.value ?? null;
}

/**
 * Opacity and transform of a faded element. Hidden elements sit offset by the given pixels
 * and ignore the pointer.
 */
export function fadeStyle(
	visible: boolean,
	offsetX = 0,
	offsetY = 0,
	durationMs: number = FADE_MS,
): CSSProperties {
	return {
		opacity: visible ? 1 : 0,
		transform: visible
			? "translate(0, 0)"
			: `translate(${offsetX}px, ${offsetY}px)`,
		transition: `opacity ${durationMs}ms ease-out, transform ${durationMs}ms ease-out`,
		pointerEvents: visible ? undefined : "none",
	};
}
