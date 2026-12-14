"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
	FastForward,
	Gauge,
	Rewind,
	Volume1,
	Volume2,
	VolumeX,
	type LucideIcon,
} from "lucide-react";
import { speedLabel } from "@/lib/playback/labels";
import { FADE_CLASS, FADE_MS, useHeldValue, usePresence } from "./usePresence";

const ICON_SIZE = "clamp(40px, 3vw, 80px)";
// A seek notice has no box behind it, so its icon and text are smaller and carry a shadow
// that keeps them readable over a bright picture.
const SEEK_ICON_SIZE = "clamp(26px, 2vw, 52px)";
const SEEK_FONT_SIZE = "clamp(1rem, 1.25vw, 2rem)";
const SEEK_OPACITY = 0.85;
const SEEK_SHADOW = "0 1px 6px rgba(0, 0, 0, 0.8)";
const SEEK_ICON_SHADOW = "drop-shadow(0 1px 4px rgba(0, 0, 0, 0.8))";

// How long a notice stays before it fades.
export const FEEDBACK_MS = 800;
// Seeks in the same direction this soon after the last one add up in one notice.
export const SEEK_CHAIN_MS = 1000;

export type FeedbackKind = "rewind" | "forward" | "volume" | "mute" | "speed";

export interface Feedback {
	kind: FeedbackKind;
	label: string;
	// Volume from 0 to 1, drawn as a bar under the label.
	level?: number | null;
}

// "+10 s" or "-30 s" from a signed number of seconds.
export function seekLabel(seconds: number): string {
	const rounded = Math.round(Math.abs(seconds));
	return `${seconds < 0 ? "-" : "+"}${rounded} s`;
}

export function volumeLabel(volume: number, muted: boolean): string {
	return muted || volume <= 0 ? "Muted" : `${Math.round(volume * 100)}%`;
}

const FEEDBACK_ICONS: Record<FeedbackKind, LucideIcon> = {
	rewind: Rewind,
	forward: FastForward,
	speed: Gauge,
	mute: VolumeX,
	volume: Volume2,
};

function isSeek(feedback: Feedback): boolean {
	return feedback.kind === "rewind" || feedback.kind === "forward";
}

function FeedbackIcon({ feedback }: { feedback: Feedback }) {
	// The icon grows with the screen width between a phone size and a large screen size.
	const props = {
		style: isSeek(feedback)
			? {
					width: SEEK_ICON_SIZE,
					height: SEEK_ICON_SIZE,
					filter: SEEK_ICON_SHADOW,
				}
			: { width: ICON_SIZE, height: ICON_SIZE },
		"aria-hidden": true,
	} as const;
	if (feedback.kind === "volume") {
		const level = feedback.level ?? 0;
		if (level <= 0) return <VolumeX {...props} />;
		if (level < 0.5) return <Volume1 {...props} />;
	}
	const Icon = FEEDBACK_ICONS[feedback.kind];
	return <Icon {...props} />;
}

export interface ActionFeedback {
	feedback: Feedback | null;
	visible: boolean;
	mounted: boolean;
	show: (feedback: Feedback) => void;
	// Shows a seek of the given seconds, added to a run of seeks in the same direction.
	showSeek: (seconds: number) => void;
	showVolume: (volume: number, muted: boolean) => void;
	showSpeed: (speed: number) => void;
}

// Distance of a seek notice from its side of the player, as a share of the player's width.
const SEEK_SIDE_INSET = "18%";

// The brief notice over the player after a seek, volume or speed change. A rewind shows
// toward the left side and a skip forward toward the right, as bare text over the picture.
// The others show in the middle inside a dark box.
// Play and pause show only on the control bar's button.
export function useActionFeedback(): ActionFeedback {
	const [current, setCurrent] = useState<Feedback | null>(null);
	const timerRef = useRef<number | null>(null);
	const seekRunRef = useRef<{
		direction: number;
		total: number;
		at: number;
	} | null>(null);
	const presence = usePresence(current !== null, FADE_MS);
	const held = useHeldValue(current);

	useEffect(
		() => () => {
			if (timerRef.current !== null)
				window.clearTimeout(timerRef.current);
		},
		[],
	);

	const show = useCallback((feedback: Feedback) => {
		setCurrent(feedback);
		if (timerRef.current !== null) window.clearTimeout(timerRef.current);
		timerRef.current = window.setTimeout(() => {
			timerRef.current = null;
			setCurrent(null);
		}, FEEDBACK_MS);
	}, []);

	const showSeek = useCallback(
		(seconds: number) => {
			if (Math.abs(seconds) < 0.5) return;
			const direction = seconds < 0 ? -1 : 1;
			const now = Date.now();
			const run = seekRunRef.current;
			const total =
				run &&
				run.direction === direction &&
				now - run.at < SEEK_CHAIN_MS
					? run.total + Math.abs(seconds)
					: Math.abs(seconds);
			seekRunRef.current = { direction, total, at: now };
			show({
				kind: direction < 0 ? "rewind" : "forward",
				label: seekLabel(direction * total),
			});
		},
		[show],
	);

	const showVolume = useCallback(
		(volume: number, muted: boolean) =>
			show({
				kind: muted ? "mute" : "volume",
				label: volumeLabel(volume, muted),
				level: muted ? 0 : volume,
			}),
		[show],
	);

	const showSpeed = useCallback(
		(speed: number) =>
			show({ kind: "speed", label: `Speed ${speedLabel(speed)}` }),
		[show],
	);

	return {
		feedback: held,
		visible: presence.visible,
		mounted: presence.mounted,
		show,
		showSeek,
		showVolume,
		showSpeed,
	};
}

export function ActionFeedbackOverlay({
	feedback,
	visible,
}: {
	feedback: Feedback;
	visible: boolean;
}) {
	const level = feedback.level;
	const seek = isSeek(feedback);
	const side =
		feedback.kind === "rewind"
			? { justifyContent: "flex-start", paddingLeft: SEEK_SIDE_INSET }
			: feedback.kind === "forward"
				? { justifyContent: "flex-end", paddingRight: SEEK_SIDE_INSET }
				: { justifyContent: "center" };
	return (
		<div
			className="absolute inset-0 flex items-center pointer-events-none"
			style={side}
			aria-live="polite"
			data-testid="action-feedback"
			data-side={
				feedback.kind === "rewind"
					? "left"
					: feedback.kind === "forward"
						? "right"
						: "center"
			}
		>
			<div
				className={
					seek
						? `${FADE_CLASS} flex flex-col items-center gap-1 text-white`
						: `${FADE_CLASS} flex flex-col items-center gap-2 rounded-2xl bg-black/60 text-white shadow-2xl`
				}
				data-boxed={seek ? "false" : "true"}
				style={{
					...(seek
						? { textShadow: SEEK_SHADOW }
						: {
								minWidth: "clamp(128px, 9vw, 240px)",
								padding:
									"clamp(16px, 1.2vw, 28px) clamp(24px, 1.8vw, 40px)",
							}),
					opacity: visible ? (seek ? SEEK_OPACITY : 1) : 0,
					transform: visible ? "scale(1)" : "scale(0.9)",
					transition: `opacity ${FADE_MS}ms ease-out, transform ${FADE_MS}ms ease-out`,
				}}
			>
				<FeedbackIcon feedback={feedback} />
				<span
					className="font-semibold whitespace-nowrap"
					style={{
						fontSize: seek
							? SEEK_FONT_SIZE
							: "clamp(1.5rem, 1.9vw, 3rem)",
						lineHeight: 1.2,
					}}
				>
					{feedback.label}
				</span>
				{level !== null && level !== undefined && (
					<div
						className="w-full h-1.5 bg-white/20 rounded-full overflow-hidden"
						role="presentation"
					>
						<div
							className="h-full bg-white rounded-full"
							style={{
								width: `${Math.round(Math.min(1, Math.max(0, level)) * 100)}%`,
							}}
						/>
					</div>
				)}
			</div>
		</div>
	);
}
