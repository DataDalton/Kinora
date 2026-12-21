"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
	Gauge,
	Volume1,
	Volume2,
	VolumeX,
	type LucideIcon,
} from "lucide-react";
import { speedLabel } from "@/lib/playback/labels";
import { FADE_CLASS, FADE_MS, useHeldValue, usePresence } from "./usePresence";

const ICON_SIZE = "clamp(40px, 3vw, 80px)";

// How long a notice stays before it fades.
export const FEEDBACK_MS = 800;

export type FeedbackKind = "volume" | "mute" | "speed";

export interface Feedback {
	kind: FeedbackKind;
	label: string;
	// Volume from 0 to 1, drawn as a bar under the label.
	level?: number | null;
}

export function volumeLabel(volume: number, muted: boolean): string {
	return muted || volume <= 0 ? "Muted" : `${Math.round(volume * 100)}%`;
}

const FEEDBACK_ICONS: Record<FeedbackKind, LucideIcon> = {
	speed: Gauge,
	mute: VolumeX,
	volume: Volume2,
};

function FeedbackIcon({ feedback }: { feedback: Feedback }) {
	// The icon grows with the screen width between a phone size and a large screen size.
	const props = {
		style: { width: ICON_SIZE, height: ICON_SIZE },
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
	showVolume: (volume: number, muted: boolean) => void;
	showSpeed: (speed: number) => void;
}

// The brief notice in the middle of the player after a volume or speed change. Seeks show on
// the seek bar, and play and pause show on the control bar's button.
export function useActionFeedback(): ActionFeedback {
	const [current, setCurrent] = useState<Feedback | null>(null);
	const timerRef = useRef<number | null>(null);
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
	return (
		<div
			className="absolute inset-0 flex items-center justify-center pointer-events-none"
			aria-live="polite"
			data-testid="action-feedback"
		>
			<div
				className={`${FADE_CLASS} flex flex-col items-center gap-2 rounded-2xl bg-black/60 text-white shadow-2xl`}
				style={{
					minWidth: "clamp(128px, 9vw, 240px)",
					padding:
						"clamp(16px, 1.2vw, 28px) clamp(24px, 1.8vw, 40px)",
					opacity: visible ? 1 : 0,
					transform: visible ? "scale(1)" : "scale(0.9)",
					transition: `opacity ${FADE_MS}ms ease-out, transform ${FADE_MS}ms ease-out`,
				}}
			>
				<FeedbackIcon feedback={feedback} />
				<span
					className="font-semibold whitespace-nowrap"
					style={{
						fontSize: "clamp(1.5rem, 1.9vw, 3rem)",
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
