import type { CSSProperties } from "react";

// How far a page's header and body stretch. Grid, list and table pages use the whole
// width beside the sidebar. Form and reading pages keep a centered maximum width so
// fields and paragraphs stay a readable length.
export type PageWidth = "wide" | "narrow";

const PAGE_WIDTH_CLASSES: Record<PageWidth, string> = {
	wide: "px-6",
	narrow: "container mx-auto px-6",
};

export function pageWidthClass(width: PageWidth): string {
	return PAGE_WIDTH_CLASSES[width];
}

// Poster grids add columns as the page widens instead of stretching each poster. Every
// poster is at least POSTER_MIN_WIDTH wide, and narrow screens always get two columns.
const POSTER_MIN_WIDTH = "12rem";

export const posterGridStyle: CSSProperties = {
	gridTemplateColumns: `repeat(auto-fill, minmax(min(${POSTER_MIN_WIDTH}, calc(50% - 0.5rem)), 1fr))`,
};

// Card grids fit as many columns as their own width allows, so a grid inside the settings
// page, where the sidebar takes part of the width, still gets cards of a usable size.
const CARD_MIN_WIDTH = "18rem";

export const cardGridStyle: CSSProperties = {
	gridTemplateColumns: `repeat(auto-fill, minmax(min(100%, ${CARD_MIN_WIDTH}), 1fr))`,
};

// Settings cards sit side by side once the page fits two of them at a readable width, and
// stack in one column below that.
const FORM_CARD_MIN_WIDTH = "40rem";

export const formCardGridStyle: CSSProperties = {
	gridTemplateColumns: `repeat(auto-fill, minmax(min(100%, ${FORM_CARD_MIN_WIDTH}), 1fr))`,
};

// The class for the panels beside a detail page's poster column. arrangeDetailPanels in
// lib/detailPanels.ts places the panels in columns, so a short panel stacks under another
// beside a tall one instead of leaving a gap. The rules live in globals.css.
export const DETAIL_PANELS_CLASS = "detail-panels";

// A panel inside the detail panels that spans every column, such as an episode list or a
// track listing. Spanning applies only to block boxes, so it overrides the inline block
// display the other panels use.
export const fullRowStyle: CSSProperties = {
	columnSpan: "all",
	display: "block",
};

// The class for a detail page body, which holds the poster column beside the content.
// The breakpoints live in globals.css because inline styles cannot respond to the width.
export const DETAIL_LAYOUT_CLASS = "detail-layout";
