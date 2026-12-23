import type { CSSProperties } from "react";

// Space kept between a menu and its button, and between a menu and the edge of the page.
const MENU_GAP = 4;
const EDGE_GAP = 8;

interface AnchoredMenuOptions {
	width: number;
	maxHeight: number;
	// How tall the menu is with everything in view, from menuContentHeight once it is on the page.
	contentHeight: number;
	gap?: number;
}

// The height a menu needs to show without scrolling, its border included.
export function menuContentHeight(menu: HTMLElement): number {
	return menu.scrollHeight + menu.offsetHeight - menu.clientHeight;
}

// Where a fixed menu goes next to its button. It lines up with the button's left edge, or with
// its right edge when it would otherwise run past the side of the page. It opens above the
// button when it does not fit below and there is more room above.
export function anchoredMenuStyle(
	button: DOMRect,
	{ width, maxHeight, contentHeight, gap = MENU_GAP }: AnchoredMenuOptions,
): CSSProperties {
	// The client width leaves out the scrollbar, which would cover the edge of the menu.
	const pageWidth = document.documentElement.clientWidth || window.innerWidth;
	const menuWidth = Math.min(width, pageWidth - 2 * EDGE_GAP);
	const lastLeft = pageWidth - EDGE_GAP - menuWidth;
	const left =
		button.left <= lastLeft ? button.left : button.right - menuWidth;

	const below = window.innerHeight - button.bottom - gap - EDGE_GAP;
	const above = button.top - gap - EDGE_GAP;
	const opensAbove =
		below < Math.min(contentHeight, maxHeight) && above > below;
	return {
		left: Math.max(EDGE_GAP, Math.min(left, lastLeft)),
		width: menuWidth,
		maxHeight: Math.max(
			Math.min(opensAbove ? above : below, maxHeight),
			120,
		),
		...(opensAbove
			? { bottom: window.innerHeight - button.top + gap }
			: { top: button.bottom + gap }),
	};
}
