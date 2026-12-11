"use client";

import { useEffect, useRef, useState, type CSSProperties } from "react";
import { ChevronsRight, Play, SkipForward, X } from "lucide-react";
import { useModalDismiss } from "@/hooks/useModalDismiss";
import type { PlaybackMarker, PlaybackNextItem } from "@/lib/api/playback";
import { SKIP_LABELS, UP_NEXT_COUNTDOWN_SECONDS } from "@/lib/playback/markers";
import { FADE_CLASS } from "./usePresence";

const ENTER_TRANSITION = "opacity 200ms ease-out, transform 200ms ease-out";

// False on the first frame and true after it, so an element mounted hidden fades in.
function useEntered(): boolean {
	const [entered, setEntered] = useState(false);
	useEffect(() => {
		const frame = window.requestAnimationFrame(() => setEntered(true));
		return () => window.cancelAnimationFrame(frame);
	}, []);
	return entered;
}

function enterStyle(entered: boolean, offsetX: number, offsetY: number) {
	return {
		opacity: entered ? 1 : 0,
		transform: entered
			? "translate(0, 0)"
			: `translate(${offsetX}px, ${offsetY}px)`,
		transition: ENTER_TRANSITION,
	} satisfies CSSProperties;
}

// Moves focus to the element once it mounts, so Enter on a keyboard or TV remote presses it.
function useFocusOnMount<T extends HTMLElement>() {
	const ref = useRef<T>(null);
	useEffect(() => {
		ref.current?.focus({ preventScroll: true });
	}, []);
	return ref;
}

const SKIP_BUTTON_CLASS =
	"watch-focus flex items-center gap-2 px-5 py-3 rounded-lg bg-black/70 text-white border border-white/20 hover:bg-white/20 transition font-semibold cursor-pointer backdrop-blur-sm focus:outline-none focus:ring-2 ring-primary";

// The Skip intro, recap, credits or preview button over the bottom right of the picture.
export function SkipButton({
	marker,
	onSkip,
	style,
}: {
	marker: PlaybackMarker;
	onSkip: () => void;
	style?: CSSProperties;
}) {
	const entered = useEntered();
	const ref = useFocusOnMount<HTMLButtonElement>();
	return (
		<button
			ref={ref}
			type="button"
			onClick={onSkip}
			className={`${SKIP_BUTTON_CLASS} ${FADE_CLASS}`}
			style={{ ...enterStyle(entered, 16, 0), ...style }}
		>
			<ChevronsRight className="w-5 h-5" />
			{SKIP_LABELS[marker.kind]}
		</button>
	);
}

// The next episode card with its artwork, title, countdown, Play now and Cancel.
export function UpNextCard({
	item,
	imageUrl,
	secondsLeft,
	onPlayNow,
	onCancel,
	style,
	open = true,
}: {
	item: PlaybackNextItem;
	imageUrl: string | null;
	// Null when the profile does not play the next episode on its own.
	secondsLeft: number | null;
	onPlayNow: () => void;
	onCancel: () => void;
	style?: CSSProperties;
	// False while the card fades out, so Escape passes to the player.
	open?: boolean;
}) {
	const entered = useEntered();
	const playRef = useFocusOnMount<HTMLButtonElement>();
	useModalDismiss({ onClose: onCancel, isOpen: open });
	const counting = secondsLeft !== null;
	const progress = counting
		? (UP_NEXT_COUNTDOWN_SECONDS - secondsLeft) / UP_NEXT_COUNTDOWN_SECONDS
		: 0;

	return (
		<div
			role="region"
			aria-label="Up next"
			className={`${FADE_CLASS} w-80 max-w-[85vw] rounded-xl overflow-hidden bg-black/80 text-white border border-white/20 shadow-2xl backdrop-blur-sm`}
			style={{ ...enterStyle(entered, 0, 16), ...style }}
		>
			<div
				className="relative w-full bg-black/70"
				style={{ aspectRatio: "16 / 9" }}
			>
				{imageUrl && (
					// eslint-disable-next-line @next/next/no-img-element -- Artwork comes from the server or TMDB at sizes next/image is not configured for.
					<img
						src={imageUrl}
						alt=""
						className="absolute inset-0 w-full h-full object-cover"
					/>
				)}
				<div
					className="absolute left-0 bottom-0 bg-primary"
					style={{
						height: 4,
						width: `${progress * 100}%`,
						transition: counting ? "width 1s linear" : undefined,
					}}
				/>
			</div>
			<div className="p-4 space-y-3">
				<div className="min-w-0">
					<p className="text-xs uppercase tracking-wider text-white/70">
						{counting
							? `Up next in ${secondsLeft} ${secondsLeft === 1 ? "second" : "seconds"}`
							: "Up next"}
					</p>
					<p className="font-semibold truncate" title={item.title}>
						{item.title}
					</p>
				</div>
				<div className="flex items-center gap-2">
					<button
						ref={playRef}
						type="button"
						onClick={onPlayNow}
						className="watch-focus flex-1 flex items-center justify-center gap-2 px-4 py-2 bg-primary text-primary-foreground rounded-lg hover:opacity-90 transition font-medium cursor-pointer focus:outline-none focus:ring-2 ring-primary"
					>
						<Play className="w-4 h-4" />
						Play now
					</button>
					<button
						type="button"
						onClick={onCancel}
						className="watch-focus flex items-center gap-2 px-4 py-2 rounded-lg bg-white/10 text-white hover:bg-white/20 transition font-medium cursor-pointer focus:outline-none focus:ring-2 ring-primary"
					>
						<X className="w-4 h-4" />
						Cancel
					</button>
				</div>
			</div>
		</div>
	);
}

// Asks whether anyone is watching before another episode starts on its own.
export function StillWatchingPrompt({
	item,
	onKeepWatching,
	onStop,
	onDismiss,
}: {
	item: PlaybackNextItem | null;
	onKeepWatching: () => void;
	onStop: () => void;
	onDismiss: () => void;
}) {
	const entered = useEntered();
	const keepRef = useFocusOnMount<HTMLButtonElement>();
	const backdrop = useModalDismiss({
		onClose: onDismiss,
		closeOnOutsideClick: true,
	});
	return (
		<div
			className={`${FADE_CLASS} absolute inset-0 flex items-center justify-center p-6 bg-black/70`}
			style={{ opacity: entered ? 1 : 0, transition: ENTER_TRANSITION }}
			{...backdrop}
		>
			<div
				role="dialog"
				aria-modal="true"
				aria-label="Are you still watching?"
				className={`${FADE_CLASS} max-w-md w-full bg-card text-card-foreground border border-border rounded-xl shadow-2xl p-6 space-y-4`}
				style={enterStyle(entered, 0, 16)}
			>
				<p className="text-lg font-semibold">Are you still watching?</p>
				{item && (
					<p className="text-sm text-muted-foreground">
						Up next is {item.title}.
					</p>
				)}
				<div className="flex flex-wrap items-center gap-2">
					<button
						ref={keepRef}
						type="button"
						onClick={onKeepWatching}
						className="watch-focus flex items-center gap-2 px-4 py-2 bg-primary text-primary-foreground rounded-lg hover:opacity-90 transition font-medium cursor-pointer focus:outline-none focus:ring-2 ring-primary"
					>
						<SkipForward className="w-4 h-4" />
						Keep watching
					</button>
					<button
						type="button"
						onClick={onStop}
						className="watch-focus px-4 py-2 bg-muted rounded-lg hover:bg-muted/80 transition font-medium cursor-pointer focus:outline-none focus:ring-2 ring-primary"
					>
						Stop watching
					</button>
				</div>
			</div>
		</div>
	);
}
