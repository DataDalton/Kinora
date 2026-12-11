"use client";

import {
	Bird,
	Cat,
	Crown,
	Dog,
	Fish,
	Flower2,
	Gamepad2,
	Ghost,
	Heart,
	Moon,
	Music,
	Rabbit,
	Rocket,
	Smile,
	Star,
	Sun,
	User,
	Zap,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { createElement } from "react";
import { PROFILE_AVATARS as AVATAR_NAMES } from "@/lib/api/profiles";

// The icon for each avatar name the backend accepts.
export const PROFILE_AVATARS: Record<string, LucideIcon> = {
	user: User,
	smile: Smile,
	star: Star,
	heart: Heart,
	cat: Cat,
	dog: Dog,
	rabbit: Rabbit,
	bird: Bird,
	fish: Fish,
	rocket: Rocket,
	ghost: Ghost,
	crown: Crown,
	"gamepad-2": Gamepad2,
	music: Music,
	sun: Sun,
	moon: Moon,
	flower: Flower2,
	zap: Zap,
};

// Avatar names in the backend's order, limited to those with an icon here.
export const PROFILE_AVATAR_NAMES: string[] = AVATAR_NAMES.filter(
	(name) => name in PROFILE_AVATARS,
);

export const PROFILE_COLORS = [
	"#3b82f6",
	"#a855f7",
	"#ec4899",
	"#ef4444",
	"#f97316",
	"#eab308",
	"#22c55e",
	"#14b8a6",
	"#06b6d4",
	"#64748b",
];

export function avatarIcon(name: string | null | undefined): LucideIcon {
	return (name && PROFILE_AVATARS[name]) || User;
}

// A rounded tile in the profile color with the avatar icon in white.
export default function ProfileAvatar({
	avatar,
	color,
	size,
}: {
	avatar: string;
	color: string;
	size: number;
}) {
	return (
		<span
			className="inline-flex items-center justify-center flex-shrink-0 text-white"
			style={{
				width: size,
				height: size,
				borderRadius: Math.round(size * 0.22),
				background: `linear-gradient(135deg, ${color}, ${color}b3)`,
			}}
			aria-hidden="true"
		>
			{createElement(avatarIcon(avatar), {
				style: { width: size * 0.55, height: size * 0.55 },
			})}
		</span>
	);
}
