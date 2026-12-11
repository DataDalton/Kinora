"use client";

import { useEffect, useRef } from "react";

export type SpatialDirection = "up" | "down" | "left" | "right";

export interface SpatialRect {
	left: number;
	top: number;
	right: number;
	bottom: number;
}

const ARROW_DIRECTIONS: Record<string, SpatialDirection> = {
	ArrowUp: "up",
	ArrowDown: "down",
	ArrowLeft: "left",
	ArrowRight: "right",
};

// Keys TV remotes and browsers send for their Back button.
const BACK_KEYS = new Set(["Escape", "GoBack", "BrowserBack", "Backspace"]);

// Distance off the movement axis counts this many times more than distance along it, so
// moving down picks the item below before an item further down and to the side.
const CROSS_AXIS_WEIGHT = 3;

// Elements that take focus. Elements can opt out with data-spatial-skip.
const FOCUSABLE_SELECTOR = [
	"a[href]",
	"button:not([disabled])",
	"input:not([disabled]):not([type=hidden])",
	"select:not([disabled])",
	"textarea:not([disabled])",
	"[tabindex]:not([tabindex='-1'])",
].join(",");

/**
 * Picks the candidate closest to the current rectangle in the given direction. A
 * candidate qualifies when its center lies beyond the current center on the movement
 * axis. The score adds the gap along the axis to the weighted offset across it, and
 * candidates that overlap the current rectangle across the axis get no cross penalty.
 * Returns the index into candidates, or -1 when nothing lies in that direction.
 */
export function pickNextFocus(
	current: SpatialRect,
	candidates: SpatialRect[],
	direction: SpatialDirection,
): number {
	const centerX = (current.left + current.right) / 2;
	const centerY = (current.top + current.bottom) / 2;
	let bestIndex = -1;
	let bestScore = Infinity;

	candidates.forEach((rect, index) => {
		const rectCenterX = (rect.left + rect.right) / 2;
		const rectCenterY = (rect.top + rect.bottom) / 2;
		let along: number;
		let across: number;
		const horizontal = direction === "left" || direction === "right";

		if (direction === "right") {
			if (rectCenterX <= centerX) return;
			along = Math.max(rect.left - current.right, 0);
		} else if (direction === "left") {
			if (rectCenterX >= centerX) return;
			along = Math.max(current.left - rect.right, 0);
		} else if (direction === "down") {
			if (rectCenterY <= centerY) return;
			along = Math.max(rect.top - current.bottom, 0);
		} else {
			if (rectCenterY >= centerY) return;
			along = Math.max(current.top - rect.bottom, 0);
		}

		if (horizontal) {
			const overlaps =
				rect.top < current.bottom && rect.bottom > current.top;
			across = overlaps ? 0 : Math.abs(rectCenterY - centerY);
		} else {
			const overlaps =
				rect.left < current.right && rect.right > current.left;
			across = overlaps
				? Math.abs(rect.left - current.left) / 10
				: Math.abs(rectCenterX - centerX);
		}

		const score = along + across * CROSS_AXIS_WEIGHT;
		if (score < bestScore) {
			bestScore = score;
			bestIndex = index;
		}
	});

	return bestIndex;
}

function isVisible(element: HTMLElement): boolean {
	if (element.closest("[data-spatial-skip]")) return false;
	if (element.closest("[aria-hidden='true'], [inert]")) return false;
	const rect = element.getBoundingClientRect();
	if (rect.width > 0 || rect.height > 0) return true;
	// Hidden elements have no box. Without layout, as in jsdom, nothing has one.
	return document.documentElement.getBoundingClientRect().width === 0;
}

function isTextEntry(element: Element | null): element is HTMLInputElement {
	if (!element) return false;
	if (element instanceof HTMLTextAreaElement) return true;
	if (!(element instanceof HTMLInputElement)) return false;
	return !["button", "checkbox", "radio", "submit", "range"].includes(
		element.type,
	);
}

// The region arrow keys move inside, the topmost open dialog when there is one.
function navigationRoot(container: HTMLElement | null): ParentNode {
	const dialogs = document.querySelectorAll<HTMLElement>(
		"[aria-modal='true']",
	);
	if (dialogs.length > 0) return dialogs[dialogs.length - 1];
	return container ?? document;
}

export function focusableElements(root: ParentNode): HTMLElement[] {
	return Array.from(
		root.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR),
	).filter(isVisible);
}

// Moves focus and keeps the element in view, which scrolls a row sideways when needed.
export function focusElement(element: HTMLElement): void {
	element.focus({ preventScroll: true });
	element.scrollIntoView?.({
		block: "nearest",
		inline: "nearest",
		behavior: "smooth",
	});
}

// Moves focus from the active element in a direction. Returns true when focus moved.
export function moveFocus(
	direction: SpatialDirection,
	container: HTMLElement | null = null,
): boolean {
	const root = navigationRoot(container);
	const elements = focusableElements(root);
	if (elements.length === 0) return false;
	const active = document.activeElement as HTMLElement | null;
	const inside =
		active && active !== document.body && elements.includes(active);

	if (!inside) {
		const preferred =
			elements.find((element) =>
				element.hasAttribute("data-spatial-default"),
			) ?? elements[0];
		focusElement(preferred);
		return true;
	}

	const others = elements.filter((element) => element !== active);
	const index = pickNextFocus(
		active.getBoundingClientRect(),
		others.map((element) => element.getBoundingClientRect()),
		direction,
	);
	if (index < 0) return false;
	focusElement(others[index]);
	return true;
}

export interface SpatialNavigationOptions {
	enabled?: boolean;
	// Called for Back and Escape when no popup handled the key.
	onBack?: () => void;
}

/**
 * Lets arrow keys and Enter move between focusable elements by their position on screen,
 * for TV browsers and remotes. Escape and the remote Back key call onBack, unless a popup
 * registered with useModalDismiss handled the key first, which marks it with
 * preventDefault. The listener sits on window, so the document listeners of popups run
 * before it. Returns a ref for the element that bounds navigation, the whole document
 * when the ref is left unattached.
 */
export function useSpatialNavigation({
	enabled = true,
	onBack,
}: SpatialNavigationOptions = {}) {
	const containerRef = useRef<HTMLDivElement>(null);
	const onBackRef = useRef(onBack);

	useEffect(() => {
		onBackRef.current = onBack;
	});

	useEffect(() => {
		if (!enabled) return;
		const handleKeyDown = (event: KeyboardEvent) => {
			if (event.defaultPrevented) return;
			if (event.altKey || event.ctrlKey || event.metaKey) return;
			const active = document.activeElement;
			const typing = isTextEntry(active);

			if (BACK_KEYS.has(event.key)) {
				// Backspace edits text, and Escape in a filled field clears focus first.
				if (event.key === "Backspace" && typing) return;
				if (event.key === "Escape" && typing && active.value) {
					active.blur();
					event.preventDefault();
					return;
				}
				if (!onBackRef.current) return;
				event.preventDefault();
				onBackRef.current();
				return;
			}

			const direction = ARROW_DIRECTIONS[event.key];
			if (direction) {
				// The caret moves inside text fields, up and down leave them.
				if (typing && (direction === "left" || direction === "right"))
					return;
				if (moveFocus(direction, containerRef.current))
					event.preventDefault();
				return;
			}

			// Buttons and links activate on Enter natively. Other focusable elements, such
			// as cards drawn as divs with a tabindex, get a click.
			if (event.key === "Enter" && active instanceof HTMLElement) {
				if (active.matches("a[href], button, input, select, textarea"))
					return;
				if (active.hasAttribute("tabindex")) {
					event.preventDefault();
					active.click();
				}
			}
		};
		window.addEventListener("keydown", handleKeyDown);
		return () => window.removeEventListener("keydown", handleKeyDown);
	}, [enabled]);

	return containerRef;
}
