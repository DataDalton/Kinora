"use client";

import { useEffect, useState, useSyncExternalStore } from "react";
import { Hourglass, ListPlus } from "lucide-react";
import { formatClock } from "@/lib/format";
import type { PartyRoom } from "@/lib/party/room";

const TICK_MS = 1000;

const STYLES = {
	overlay: {
		box: "flex flex-wrap items-center justify-center gap-2 px-3 py-1.5 rounded-lg bg-black/60 text-white text-sm font-medium",
		button: "flex items-center gap-1.5 px-2.5 py-1 rounded-md bg-white/10 hover:bg-white/20 transition text-sm font-medium cursor-pointer",
	},
	panel: {
		box: "flex flex-wrap items-center gap-2 mx-4 mb-2 px-3 py-2 rounded-lg bg-muted text-sm",
		button: "flex items-center gap-1.5 px-2.5 py-1 rounded-md bg-primary text-primary-foreground hover:opacity-90 transition text-xs font-medium cursor-pointer",
	},
};

// Seconds left on the server clock until endsAt, read again every second.
function useSecondsLeft(room: PartyRoom, endsAt: number | null): number {
	const [, setTick] = useState(0);
	useEffect(() => {
		if (endsAt === null) return;
		const timer = window.setInterval(
			() => setTick((count) => count + 1),
			TICK_MS,
		);
		return () => window.clearInterval(timer);
	}, [endsAt]);
	if (endsAt === null) return 0;
	return Math.max(0, Math.ceil(endsAt - room.serverNow()));
}

// The countdown to the party's end while one runs. A party whose items ran out offers the
// people who may queue a way to add something, the host in any party and everyone in a party
// playing songs, and an idle party asks everyone whether they are
// still watching. Hidden once the server withdraws the countdown.
export default function PartyClosingBanner({
	room,
	tone,
	onAddSomething,
}: {
	room: PartyRoom;
	tone: "overlay" | "panel";
	// Opens the queue. Without it, or for someone who may not queue, the banner shows only the countdown.
	onAddSomething?: () => void;
}) {
	const view = useSyncExternalStore(
		room.subscribe,
		room.getView,
		room.getView,
	);
	const closing = view.ended ? null : view.closing;
	const secondsLeft = useSecondsLeft(room, closing?.endsAt ?? null);
	if (!closing) return null;
	const styles = STYLES[tone];
	const left = formatClock(secondsLeft);
	const idle = closing.reason === "idle";
	const mayQueue = view.me.isHost || view.party.mediaType === "track";
	const canQueue = mayQueue && onAddSomething !== undefined;

	return (
		<div className={styles.box} role="status" aria-live="polite">
			<Hourglass className="w-4 h-4 shrink-0" />
			<span>
				{idle
					? `Still watching? Party ends in ${left}`
					: `Party ends in ${left}`}
			</span>
			{idle ? (
				<button
					type="button"
					onClick={() => room.sendHere()}
					className={styles.button}
				>
					I&apos;m here
				</button>
			) : (
				canQueue && (
					<button
						type="button"
						onClick={onAddSomething}
						className={styles.button}
					>
						<ListPlus className="w-4 h-4" />
						Add something
					</button>
				)
			)}
		</div>
	);
}
