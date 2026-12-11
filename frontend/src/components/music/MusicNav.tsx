"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import {
	Clock,
	Folder,
	Heart,
	Library,
	ListMusic,
	Music2,
	Play,
	type LucideIcon,
} from "lucide-react";
import { usePermissions } from "@/contexts/PermissionContext";
import { useMusicPlayer } from "@/components/player/MusicPlayerContext";
import { playableQueue, type TrackCard } from "@/lib/api/musicLibrary";

interface NavEntry {
	href: string;
	label: string;
	icon: LucideIcon;
	permission: string;
}

const ENTRIES: NavEntry[] = [
	{
		href: "/music",
		label: "Library",
		icon: Library,
		permission: "music.view",
	},
	{
		href: "/music/playlists",
		label: "Playlists and mixes",
		icon: ListMusic,
		permission: "music.play",
	},
	{
		href: "/music/liked",
		label: "Liked",
		icon: Heart,
		permission: "music.play",
	},
	{
		href: "/music/recent",
		label: "Recently played",
		icon: Clock,
		permission: "music.play",
	},
	{
		href: "/music/folders",
		label: "Folders",
		icon: Folder,
		permission: "music.view",
	},
];

// Links between the parts of the music section. Each shows only with the permission it needs.
export function MusicNav() {
	const pathname = usePathname() ?? "";
	const { hasPermission } = usePermissions();
	const entries = ENTRIES.filter((entry) => hasPermission(entry.permission));
	if (entries.length <= 1) return null;
	return (
		<nav aria-label="Music sections" className="flex gap-2 flex-wrap mb-6">
			{entries.map(({ href, label, icon: Icon }) => {
				const active =
					href === "/music"
						? pathname === "/music"
						: pathname.startsWith(href);
				return (
					<Link
						key={href}
						href={href}
						aria-current={active ? "page" : undefined}
						className={`flex items-center gap-2 px-4 py-2 rounded-lg font-medium transition ${
							active
								? "bg-primary text-primary-foreground shadow-lg"
								: "bg-card text-foreground hover:bg-accent"
						}`}
					>
						<Icon className="w-4 h-4" />
						{label}
					</Link>
				);
			})}
		</nav>
	);
}

// Up to four covers in a square, or a note icon without any.
export function CoverCollage({
	urls,
	label,
}: {
	urls: string[];
	label: string;
}) {
	const covers = urls.filter(Boolean).slice(0, 4);
	if (covers.length === 0)
		return (
			<div
				className="aspect-square w-full bg-accent/50 flex items-center justify-center"
				aria-label={label}
				role="img"
			>
				<Music2 className="w-16 h-16 text-muted-foreground/50" />
			</div>
		);
	if (covers.length < 4)
		return (
			// eslint-disable-next-line @next/next/no-img-element -- Covers come from several hosts, some outside images.remotePatterns.
			<img
				src={covers[0]}
				alt={label}
				className="aspect-square w-full object-cover"
			/>
		);
	return (
		<div
			className="aspect-square w-full grid grid-cols-2"
			role="img"
			aria-label={label}
		>
			{covers.map((url, index) => (
				// eslint-disable-next-line @next/next/no-img-element -- Covers come from several hosts, some outside images.remotePatterns.
				<img
					key={`${url}-${index}`}
					src={url}
					alt=""
					className="w-full h-full object-cover"
				/>
			))}
		</div>
	);
}

// Plays every playable track of a list from the first, or shuffled.
export function PlayAllButton({
	tracks,
	label = "Play",
}: {
	tracks: TrackCard[];
	label?: string;
}) {
	const player = useMusicPlayer();
	const queue = playableQueue(tracks);
	return (
		<button
			type="button"
			onClick={() => player.playQueue(queue, 0)}
			disabled={queue.length === 0}
			className="flex items-center gap-2 px-4 py-2 bg-primary text-primary-foreground rounded-lg hover:opacity-90 transition font-medium cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
		>
			<Play className="w-4 h-4" />
			{label}
		</button>
	);
}
