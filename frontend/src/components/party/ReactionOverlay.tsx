"use client";

import {
	forwardRef,
	useCallback,
	useEffect,
	useImperativeHandle,
	useRef,
	useState,
	type CSSProperties,
} from "react";
import { reactionChoice } from "./reactions";

// How long one reaction floats up before it is gone.
const FLOAT_MS = 2600;
// Reactions on screen at once. Older ones leave first when more arrive.
const MAX_FLOATING = 24;

const FLOAT_CSS = `@keyframes kinora-reaction-float {
	0% { opacity: 0; transform: translate(0, 0) scale(0.6); }
	12% { opacity: 1; transform: translate(0, -24px) scale(1.1); }
	100% { opacity: 0; transform: translate(var(--drift), -260px) scale(1); }
}
@media (prefers-reduced-motion: reduce) {
	.kinora-reaction { animation-duration: 1ms !important; }
}`;

interface Floating {
	id: number;
	kind: string;
	by: string | null;
	left: number;
	drift: number;
}

export interface ReactionOverlayHandle {
	show: (kind: string, by?: string | null) => void;
}

// Reactions rising over the right side of the picture. Callers push reactions with show.
const ReactionOverlay = forwardRef<ReactionOverlayHandle, { bottom: number }>(
	function ReactionOverlay({ bottom }, ref) {
		const [floating, setFloating] = useState<Floating[]>([]);
		const nextId = useRef(0);
		const timers = useRef(new Set<number>());

		const show = useCallback((kind: string, by: string | null = null) => {
			if (!reactionChoice(kind)) return;
			const id = ++nextId.current;
			setFloating((current) =>
				[
					...current,
					{
						id,
						kind,
						by,
						left: 8 + Math.random() * 70,
						drift: Math.round((Math.random() - 0.5) * 60),
					},
				].slice(-MAX_FLOATING),
			);
			const timer = window.setTimeout(() => {
				timers.current.delete(timer);
				setFloating((current) =>
					current.filter((item) => item.id !== id),
				);
			}, FLOAT_MS);
			timers.current.add(timer);
		}, []);

		useImperativeHandle(ref, () => ({ show }), [show]);

		useEffect(() => {
			const pending = timers.current;
			return () => {
				pending.forEach((timer) => window.clearTimeout(timer));
				pending.clear();
			};
		}, []);

		return (
			<div
				className="absolute right-0 pointer-events-none"
				style={{ bottom, width: 160, height: 300 }}
				aria-hidden="true"
			>
				<style>{FLOAT_CSS}</style>
				{floating.map((item) => {
					const choice = reactionChoice(item.kind);
					if (!choice) return null;
					const { Icon } = choice;
					return (
						<div
							key={item.id}
							className="kinora-reaction absolute flex flex-col items-center"
							style={
								{
									left: `${item.left}%`,
									bottom: 0,
									animation: `kinora-reaction-float ${FLOAT_MS}ms ease-out forwards`,
									"--drift": `${item.drift}px`,
								} as CSSProperties
							}
						>
							<Icon
								className="w-8 h-8"
								style={{
									color: choice.color,
									fill: choice.color,
									filter: "drop-shadow(0 2px 4px rgba(0,0,0,0.6))",
								}}
							/>
							{item.by && (
								<span
									className="text-xs text-white truncate"
									style={{
										maxWidth: 90,
										textShadow: "0 1px 3px rgba(0,0,0,0.8)",
									}}
								>
									{item.by}
								</span>
							)}
						</div>
					);
				})}
			</div>
		);
	},
);

export default ReactionOverlay;
