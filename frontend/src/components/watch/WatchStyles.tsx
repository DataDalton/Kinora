// Watch mode rules that have no utility class in the app, such as focus rings for remote
// navigation, card lift on focus and rows that scroll sideways without a scrollbar.
const WATCH_CSS = String.raw`
.watch-focus:focus { outline: none; }
.watch-focus:focus-visible {
	outline: 3px solid var(--color-primary);
	outline-offset: 3px;
}
.watch-card,
.watch-card-group {
	transition: transform 160ms ease, box-shadow 160ms ease;
	outline: none;
}
.watch-card-link {
	outline: none;
}
/* A card with parts outside its link, such as a footer of actions, grows as one piece. */
.watch-card:focus-visible,
.watch-card:hover,
.watch-card-group:hover,
.watch-card-group:has(.watch-card-link:focus-visible) {
	transform: scale(1.05);
	box-shadow: 0 0 0 3px var(--color-primary), 0 14px 32px rgba(0, 0, 0, 0.6);
	position: relative;
	z-index: 1;
}
/* The remove button of a Continue Watching card. It shows with the pointer or the focus on the
   card, and always on touch screens. The card stays raised while the pointer is on the button. */
.watch-continue:hover { z-index: 2; }
.watch-continue:hover .watch-card {
	transform: scale(1.05);
	box-shadow: 0 0 0 3px var(--color-primary), 0 14px 32px rgba(0, 0, 0, 0.6);
}
.watch-continue-remove {
	position: absolute;
	top: 10px;
	right: 10px;
	z-index: 2;
	display: flex;
	align-items: center;
	justify-content: center;
	width: 32px;
	height: 32px;
	border-radius: 9999px;
	background: rgba(0, 0, 0, 0.75);
	color: #fff;
	opacity: 0;
	transition: opacity 160ms ease, background 160ms ease;
}
.watch-continue:hover .watch-continue-remove,
.watch-continue:focus-within .watch-continue-remove { opacity: 1; }
.watch-continue-remove:hover { background: #000; }
@media (hover: none) {
	.watch-continue-remove { opacity: 1; }
}
/* Tiles of a grid that are off screen are neither laid out nor painted. They stay in the
   page, so focus movement and scroll positions work as if they were. Each tile keeps its last
   height, and a tile that was never shown counts with the height of its picture and caption. */
.watch-grid > * {
	content-visibility: auto;
	contain-intrinsic-height: auto calc(1.5 * clamp(124px, 13vw, 220px) + 48px);
}
.watch-grid-square > * {
	contain-intrinsic-height: auto calc(clamp(124px, 13vw, 220px) + 56px);
}
.watch-row {
	scrollbar-width: none;
	scroll-snap-type: x proximity;
	overscroll-behavior-x: contain;
	scroll-padding-inline: var(--watch-gutter);
}
.watch-row::-webkit-scrollbar { display: none; }
.watch-row > * { scroll-snap-align: start; }
/* A row's cut off ends fade out, and arrow buttons at those ends show on mouse hover. */
.watch-scroll {
	position: relative;
	--watch-fade-back: 0px;
	--watch-fade-forward: 0px;
}
.watch-scroll[data-edge-back] { --watch-fade-back: clamp(24px, 4vw, 64px); }
.watch-scroll[data-edge-forward] { --watch-fade-forward: clamp(24px, 4vw, 64px); }
.watch-scroll > .watch-row {
	-webkit-mask-image: linear-gradient(to right, transparent 0, #000 var(--watch-fade-back), #000 calc(100% - var(--watch-fade-forward)), transparent 100%);
	mask-image: linear-gradient(to right, transparent 0, #000 var(--watch-fade-back), #000 calc(100% - var(--watch-fade-forward)), transparent 100%);
}
.watch-scroll-arrow {
	position: absolute;
	top: 50%;
	z-index: 2;
	display: flex;
	align-items: center;
	justify-content: center;
	width: clamp(40px, 2.6vw, 56px);
	height: clamp(40px, 2.6vw, 56px);
	border-radius: 9999px;
	color: #fff;
	background-color: rgba(0, 0, 0, 0.7);
	border: 1px solid rgba(255, 255, 255, 0.2);
	box-shadow: 0 8px 24px rgba(0, 0, 0, 0.5);
	opacity: 0;
	pointer-events: none;
	transform: translateY(-50%) scale(0.9);
	transition: opacity 160ms ease, transform 160ms ease, background-color 160ms ease;
}
.watch-scroll-back { left: max(8px, calc(var(--watch-gutter, 16px) / 2 - 20px)); }
.watch-scroll-forward { right: max(8px, calc(var(--watch-gutter, 16px) / 2 - 20px)); }
.watch-scroll:hover .watch-scroll-arrow {
	opacity: 1;
	pointer-events: auto;
	transform: translateY(-50%) scale(1);
}
.watch-scroll-arrow:hover { background-color: var(--color-primary); }
.watch-scroll-arrow:focus-visible {
	opacity: 1;
	pointer-events: auto;
	outline: 3px solid var(--color-primary);
	outline-offset: 2px;
}
@media (hover: none) {
	.watch-scroll-arrow { display: none; }
}
.watch-hero-shade {
	background:
		linear-gradient(to top, var(--color-background) 0%, rgba(10, 10, 10, 0.55) 45%, rgba(10, 10, 10, 0.1) 100%),
		linear-gradient(to right, rgba(10, 10, 10, 0.85) 0%, rgba(10, 10, 10, 0) 70%);
}
/* A round icon button that shows its data-tip label above itself on hover and keyboard focus. */
.watch-icon-button {
	position: relative;
	display: inline-flex;
	align-items: center;
	justify-content: center;
	flex-shrink: 0;
	width: clamp(32px, 2.2vw, 44px);
	height: clamp(32px, 2.2vw, 44px);
	border-radius: 9999px;
	color: var(--color-foreground);
	background-color: rgba(255, 255, 255, 0.08);
	border: 1px solid rgba(255, 255, 255, 0.12);
	cursor: pointer;
	transition: background-color 160ms ease, color 160ms ease;
}
.watch-icon-button:hover,
.watch-icon-button:focus-visible {
	background-color: rgba(255, 255, 255, 0.2);
}
.watch-icon-button:disabled { opacity: 0.5; cursor: default; }
.watch-icon-button svg {
	width: clamp(16px, 1.1vw, 22px);
	height: clamp(16px, 1.1vw, 22px);
}
.watch-icon-button[data-tip]::after {
	content: attr(data-tip);
	position: absolute;
	left: 50%;
	bottom: calc(100% + 8px);
	transform: translateX(-50%) translateY(4px);
	white-space: nowrap;
	padding: 4px 10px;
	border-radius: 6px;
	font-size: 0.8125rem;
	font-weight: 500;
	line-height: 1.4;
	color: #fff;
	background-color: rgba(0, 0, 0, 0.88);
	border: 1px solid rgba(255, 255, 255, 0.15);
	box-shadow: 0 6px 18px rgba(0, 0, 0, 0.5);
	opacity: 0;
	pointer-events: none;
	transition: opacity 120ms ease, transform 120ms ease;
	z-index: 20;
}
.watch-icon-button[data-tip]:hover::after,
.watch-icon-button[data-tip]:focus-visible::after {
	opacity: 1;
	transform: translateX(-50%) translateY(0);
}
/* The banner of a browse page. Two rows of backdrops pan in opposite directions under a shade. */
.watch-banner {
	min-height: clamp(280px, 30vw, 460px);
	display: flex;
	flex-direction: column;
	justify-content: flex-end;
	background-color: var(--color-card);
}
.watch-banner-collage {
	position: absolute;
	inset: -8% -4%;
	display: flex;
	flex-direction: column;
	gap: 10px;
	transform: rotate(-3deg);
	opacity: 0.7;
}
.watch-banner-row {
	flex: 1 1 0;
	min-height: 0;
	overflow: hidden;
}
.watch-banner-track {
	display: flex;
	gap: 10px;
	height: 100%;
	width: max-content;
	animation: watch-banner-pan 240s linear infinite;
	will-change: transform;
}
.watch-banner-track-reverse { animation-direction: reverse; }
.watch-banner-tile {
	height: 100%;
	width: auto;
	flex-shrink: 0;
	object-fit: cover;
	border-radius: 10px;
	background-color: var(--color-muted);
}
/* Each track holds its tiles twice, so moving by half its width loops without a jump. The gap
   after the last tile is added back so both copies line up. */
@keyframes watch-banner-pan {
	from { transform: translateX(0); }
	to { transform: translateX(calc(-50% - 5px)); }
}
.watch-banner-shade {
	background:
		linear-gradient(to top, var(--color-background) 0%, rgba(10, 10, 10, 0.6) 45%, rgba(10, 10, 10, 0.35) 100%),
		linear-gradient(to right, rgba(10, 10, 10, 0.85) 0%, rgba(10, 10, 10, 0.2) 75%);
}
.watch-banner-content {
	padding: 96px var(--watch-gutter) 32px;
}
.watch-clamp-3 {
	display: -webkit-box;
	-webkit-line-clamp: 3;
	-webkit-box-orient: vertical;
	overflow: hidden;
}
/* Utility classes no other page uses yet. The dev server only renders classes it
   has already compiled, so Watch mode defines them here. */
.-bottom-2 { bottom: -0.5rem; }
.bg-black { background-color: #000; }
.bg-black\/70 { background-color: rgba(0, 0, 0, 0.7); }
.bg-white\/15 { background-color: rgba(255, 255, 255, 0.15); }
.bg-white\/20 { background-color: rgba(255, 255, 255, 0.2); }
.border-white\/20 { border-color: rgba(255, 255, 255, 0.2); }
.border-white\/40 { border-color: rgba(255, 255, 255, 0.4); }
.gap-5 { gap: 1.25rem; }
.gap-10 { gap: 2.5rem; }
.group:hover .group-hover\:text-foreground { color: var(--color-foreground); }
.h-1 { height: 0.25rem; }
.hover\:bg-white\/10:hover { background-color: rgba(255, 255, 255, 0.1); }
.left-5 { left: 1.25rem; }
.mb-10 { margin-bottom: 2.5rem; }
.mt-10 { margin-top: 2.5rem; }
.mt-12 { margin-top: 3rem; }
.min-h-full { min-height: 100%; }
.object-left { object-position: left; }
.overflow-x-hidden { overflow-x: hidden; }
.pb-12 { padding-bottom: 3rem; }
.pb-16 { padding-bottom: 4rem; }
.px-5 { padding-left: 1.25rem; padding-right: 1.25rem; }
.self-center { align-self: center; }
.self-start { align-self: flex-start; }
.space-y-5 > :not(:last-child) { margin-bottom: 1.25rem; }
.space-y-10 > :not(:last-child) { margin-bottom: 2.5rem; }
.tabular-nums { font-variant-numeric: tabular-nums; }
.text-foreground\/80 { color: rgba(250, 250, 250, 0.8); }
.text-white\/70 { color: rgba(255, 255, 255, 0.7); }
.text-white\/85 { color: rgba(255, 255, 255, 0.85); }
.w-14 { width: 3.5rem; }
@media (min-width: 40rem) {
	.sm\:flex-row { flex-direction: row; }
}
[data-watch-root] {
	--watch-gutter: clamp(16px, 4vw, 64px);
}
@media (prefers-reduced-motion: reduce) {
	.watch-card,
	.watch-card-group,
	.watch-scroll-arrow { transition: none; }
	.watch-banner-track { animation: none; }
	.watch-card:focus-visible,
	.watch-card:hover,
	.watch-continue:hover .watch-card,
	.watch-card-group:hover,
	.watch-card-group:has(.watch-card-link:focus-visible) { transform: none; }
}
`;

export default function WatchStyles() {
	return <style>{WATCH_CSS}</style>;
}
