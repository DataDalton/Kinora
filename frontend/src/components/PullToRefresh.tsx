"use client";

import { useEffect, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { RefreshCw } from "lucide-react";

// Pulling down from the top of a page reloads its data, for Kinora installed on the home
// screen, where the browser's own pull to refresh is missing.
const PULL_TRIGGER_PX = 80;
const PULL_MAX_PX = 120;
// The finger moves further than the indicator, which gives the pull some resistance.
const PULL_RESISTANCE = 0.5;

function installedApp(): boolean {
	return (
		window.matchMedia?.("(display-mode: standalone)").matches === true ||
		(navigator as Navigator & { standalone?: boolean }).standalone === true
	);
}

// True when the touched element or anything around it is scrolled away from its top, in
// which case the drag is an ordinary scroll back up.
function scrolledAbove(target: EventTarget | null): boolean {
	if (window.scrollY > 0) return true;
	for (
		let node = target instanceof Element ? target : null;
		node;
		node = node.parentElement
	) {
		if (node.scrollTop > 0) return true;
	}
	return false;
}

export default function PullToRefresh() {
	const queryClient = useQueryClient();
	const [pull, setPull] = useState(0);
	const [refreshing, setRefreshing] = useState(false);

	useEffect(() => {
		if (!installedApp()) return;
		let startY: number | null = null;
		let distance = 0;

		const onStart = (event: TouchEvent) => {
			const blocked =
				event.touches.length !== 1 ||
				scrolledAbove(event.target) ||
				document.querySelector("video") !== null;
			startY = blocked ? null : event.touches[0].clientY;
			distance = 0;
		};
		const onMove = (event: TouchEvent) => {
			if (startY === null) return;
			const moved = event.touches[0].clientY - startY;
			if (moved <= 0 || scrolledAbove(event.target)) {
				startY = null;
				distance = 0;
				setPull(0);
				return;
			}
			distance = Math.min(PULL_MAX_PX, moved * PULL_RESISTANCE);
			setPull(distance);
		};
		const onEnd = () => {
			const triggered = startY !== null && distance >= PULL_TRIGGER_PX;
			startY = null;
			distance = 0;
			setPull(0);
			if (!triggered) return;
			setRefreshing(true);
			queryClient.invalidateQueries().finally(() => setRefreshing(false));
		};

		window.addEventListener("touchstart", onStart, { passive: true });
		window.addEventListener("touchmove", onMove, { passive: true });
		window.addEventListener("touchend", onEnd);
		window.addEventListener("touchcancel", onEnd);
		return () => {
			window.removeEventListener("touchstart", onStart);
			window.removeEventListener("touchmove", onMove);
			window.removeEventListener("touchend", onEnd);
			window.removeEventListener("touchcancel", onEnd);
		};
	}, [queryClient]);

	if (pull === 0 && !refreshing) return null;
	const offset = refreshing ? PULL_TRIGGER_PX : pull;
	return (
		<div
			aria-hidden={!refreshing}
			role="status"
			className="fixed left-0 right-0 flex justify-center pointer-events-none"
			style={{
				top: "var(--safe-top)",
				zIndex: 90,
				transform: `translateY(${offset - 24}px)`,
				opacity: Math.min(1, offset / PULL_TRIGGER_PX),
			}}
		>
			<span className="p-2 rounded-full bg-card border border-border shadow-lg">
				<RefreshCw
					className={`w-5 h-5 text-primary ${refreshing ? "animate-spin" : ""}`}
					style={
						refreshing
							? undefined
							: { transform: `rotate(${offset * 3}deg)` }
					}
				/>
			</span>
		</div>
	);
}
