import {
	Flame,
	Frown,
	Heart,
	Laugh,
	PartyPopper,
	Sparkles,
	type LucideIcon,
} from "lucide-react";
import type { ReactionKind } from "@/lib/party/api";

export interface ReactionChoice {
	kind: ReactionKind;
	label: string;
	Icon: LucideIcon;
	color: string;
}

// The reactions in the order the reaction bar shows them.
export const REACTIONS: ReactionChoice[] = [
	{ kind: "heart", label: "Love", Icon: Heart, color: "#f43f5e" },
	{ kind: "laugh", label: "Funny", Icon: Laugh, color: "#facc15" },
	{ kind: "wow", label: "Wow", Icon: Sparkles, color: "#38bdf8" },
	{ kind: "sad", label: "Sad", Icon: Frown, color: "#a78bfa" },
	{ kind: "fire", label: "Fire", Icon: Flame, color: "#fb923c" },
	{ kind: "clap", label: "Cheer", Icon: PartyPopper, color: "#4ade80" },
];

export function reactionChoice(kind: string): ReactionChoice | undefined {
	return REACTIONS.find((choice) => choice.kind === kind);
}
