"use client";

import { useEffect } from "react";

// On a touch screen the back gesture closes the dialog or menu on top instead of leaving
// the page under it. Opening one adds a history entry, and going back from that entry
// closes what opened it.
const OVERLAY_SELECTOR =
	'.fixed.inset-0:has(> [class*="max-w-"]), [role="dialog"], [data-back-closes]';
const MARK = "kinoraOverlay";

function openOverlays(): HTMLElement[] {
	return [...document.querySelectorAll<HTMLElement>(OVERLAY_SELECTOR)].filter(
		(overlay) => overlay.getClientRects().length > 0,
	);
}

// Closes one overlay the way a person would, by Escape first, then its backdrop, then a
// close or cancel button, stopping as soon as it is gone.
function closeOverlay(overlay: HTMLElement) {
	const gone = () => !overlay.isConnected;
	document.dispatchEvent(
		new KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
	);
	requestAnimationFrame(() => {
		if (gone()) return;
		const backdrop =
			overlay.querySelector<HTMLElement>(":scope > .absolute.inset-0") ??
			overlay;
		backdrop.click();
		requestAnimationFrame(() => {
			if (gone()) return;
			const button = [
				...overlay.querySelectorAll<HTMLButtonElement>("button"),
			].find((candidate) =>
				/^(close|cancel)\b/i.test(
					candidate.getAttribute("aria-label") ??
						candidate.textContent?.trim() ??
						"",
				),
			);
			button?.click();
		});
	});
}

export default function BackClosesOverlays() {
	useEffect(() => {
		if (!window.matchMedia?.("(pointer: coarse)").matches) return;
		let frame = 0;
		let count = 0;
		// The address the history entry was added on. A page change while an overlay is
		// open leaves that entry behind, and it must not be taken back.
		let markedHref: string | null = null;

		const check = () => {
			frame = 0;
			const now = openOverlays().length;
			if (count === 0 && now > 0) {
				history.pushState({ ...history.state, [MARK]: true }, "");
				markedHref = location.href;
			} else if (count > 0 && now === 0) {
				const ownEntry =
					history.state?.[MARK] === true &&
					markedHref === location.href;
				markedHref = null;
				if (ownEntry) history.back();
			}
			count = now;
		};
		const schedule = () => {
			if (!frame) frame = requestAnimationFrame(check);
		};
		const onPopState = () => {
			const overlays = openOverlays();
			if (overlays.length === 0) return;
			// Going back already removed the entry, so closing must not take another.
			markedHref = null;
			closeOverlay(overlays[overlays.length - 1]);
		};

		const observer = new MutationObserver(schedule);
		observer.observe(document.body, { childList: true, subtree: true });
		window.addEventListener("popstate", onPopState);
		return () => {
			observer.disconnect();
			window.removeEventListener("popstate", onPopState);
			if (frame) cancelAnimationFrame(frame);
		};
	}, []);
	return null;
}
