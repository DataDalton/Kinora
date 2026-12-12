"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
	ArrowLeftRight,
	Bookmark,
	BookMarked,
	Scissors,
	Dices,
	Film,
	HardDriveDownload,
	Home,
	Library,
	LayoutDashboard,
	MonitorPlay,
	Music,
	Quote,
	Search,
	Settings2,
	Sparkles,
	Tv,
	Users,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";
import WatchRemoteControls from "@/components/remote/WatchRemoteControls";
import { useOptionalPermissions } from "@/contexts/PermissionContext";
import { useModalDismiss } from "@/hooks/useModalDismiss";
import type { ViewerProfile } from "@/lib/api/watch";
import ProfileAvatar from "./ProfileAvatar";
import { leaveWatchMode } from "./StartInWatchModeRedirect";

type BarLink = { href: string; label: string; icon: LucideIcon };
// A browse link with the view permissions that open it. Any one of them is enough.
type BrowseLink = BarLink & { permissions: string[] };

const HOME_LINK: BarLink = { href: "/watch", label: "Home", icon: Home };
// Right of Home. Icons on medium screens, labels on wide ones, and only in the profile
// menu on phones.
const BROWSE_LINKS: BrowseLink[] = [
	{
		href: "/watch/movies",
		label: "Movies",
		icon: Film,
		permissions: ["movies.view"],
	},
	{
		href: "/watch/shows",
		label: "Shows",
		icon: MonitorPlay,
		permissions: ["shows.view", "anime.view"],
	},
	{
		href: "/watch/music",
		label: "Music",
		icon: Music,
		permissions: ["music.view"],
	},
	{
		href: "/watch/collections",
		label: "Collections",
		icon: Library,
		permissions: [],
	},
];

// The browse links the signed-in account may open.
function useBrowseLinks(): BrowseLink[] {
	const permissions = useOptionalPermissions();
	return BROWSE_LINKS.filter(
		(link) =>
			link.permissions.length === 0 ||
			link.permissions.some(
				(permission) =>
					permissions?.hasPermission(permission) !== false,
			),
	);
}
// Right of the bar, before casting and the profile. Icons with labels on wide screens, icons
// alone with a tooltip on medium ones, and only in the profile menu on phones.
const DISCOVERY_LINKS: BarLink[] = [
	{ href: "/watch/picker", label: "Pick something", icon: Dices },
	{ href: "/watch/quotes", label: "Find a line", icon: Quote },
	{ href: "/watch/later", label: "Up Later", icon: Bookmark },
];

// Breakpoints of the bar in plain CSS, since utility classes new to the app are not built in development.
const TOP_BAR_CSS = `
.watch-bar-label,
.watch-bar-search-text,
.watch-bar-discovery-label { display: none; }
.watch-bar-discovery,
.watch-bar-browse { display: none; }
.watch-bar-search { flex: 0 0 auto; }
@media (min-width: 640px) {
	.watch-bar-browse { display: flex; }
	.watch-menu-phone { display: none; }
}
@media (min-width: 768px) {
	.watch-bar-discovery { display: flex; }
}
@media (min-width: 1024px) {
	.watch-bar-search-text { display: inline; }
	.watch-bar-search { flex: 0 1 460px; min-width: 180px; }
}
@media (min-width: 1280px) {
	.watch-bar-label { display: inline; }
}
@media (min-width: 1600px) {
	.watch-bar-discovery-label { display: inline; }
}
`;

// The bar fades into the artwork at the top of a page. Once the page scrolls, it turns almost
// opaque, so the page's text never shows through its labels. It has no backdrop filter, which
// would make the bar the containing block of the profile menu's full screen overlay.
const BAR_AT_TOP =
	"linear-gradient(to bottom, rgba(10, 10, 10, 0.92), rgba(10, 10, 10, 0))";
const BAR_SCROLLED = "rgba(10, 10, 10, 0.98)";

// True once the Watch screen's scroll container has moved down from the top.
function useScrolled(header: HTMLElement | null): boolean {
	const [scrolled, setScrolled] = useState(false);
	useEffect(() => {
		const scroller = header?.closest<HTMLElement>("[data-watch-scroll]");
		if (!scroller) return;
		const update = () => setScrolled(scroller.scrollTop > 0);
		update();
		scroller.addEventListener("scroll", update, { passive: true });
		return () => scroller.removeEventListener("scroll", update);
	}, [header]);
	return scrolled;
}

function linkClass(current: boolean): string {
	return `watch-focus flex items-center gap-2 px-3 py-2 rounded-lg transition font-medium whitespace-nowrap ${
		current
			? "bg-white/15 text-white"
			: "text-white/70 hover:text-white hover:bg-white/10"
	}`;
}
const DISCOVERY_MENU: { href: string; label: string; icon: LucideIcon }[] = [
	{ href: "/watch/later", label: "Up Later", icon: Bookmark },
	{ href: "/watch/picker", label: "Pick something", icon: Dices },
	{ href: "/watch/quotes", label: "Find a line", icon: Quote },
	{ href: "/watch/review", label: "Year in review", icon: Sparkles },
];

function isCurrent(pathname: string, href: string): boolean {
	if (href === "/watch") return pathname === "/watch";
	return pathname === href || pathname.startsWith(`${href}/`);
}

// Where the profile menu opens below the bar, and the space it keeps above the bottom of the screen.
const PROFILE_MENU_TOP = 64;
const PROFILE_MENU_BOTTOM_GAP = 16;

function ProfileMenu({
	profile,
	onClose,
}: {
	profile: ViewerProfile | null;
	onClose: () => void;
}) {
	const router = useRouter();
	const backdropProps = useModalDismiss({
		onClose,
		closeOnOutsideClick: true,
	});
	const permissions = useOptionalPermissions();
	const kids = profile?.isKids === true;
	const browseLinks = useBrowseLinks();
	// Device downloads live on a manage page, which a kids profile cannot open.
	const canDownloadToDevice =
		!kids &&
		permissions?.hasPermission("playback.download_device") === true;
	const itemClass =
		"watch-focus w-full flex items-center gap-3 px-4 py-3 rounded-lg hover:bg-accent transition text-left cursor-pointer";

	const go = (href: string) => {
		onClose();
		router.push(href);
	};

	return (
		<div className="fixed inset-0 z-50" {...backdropProps}>
			<div
				role="dialog"
				aria-modal="true"
				aria-label="Profile menu"
				className="absolute bg-card text-card-foreground border border-border rounded-xl shadow-2xl p-2"
				// On a phone the menu also holds the pages the bar has no room for, so it
				// scrolls inside the screen and never grows wider than it.
				style={{
					top: `calc(${PROFILE_MENU_TOP}px + var(--safe-top))`,
					right: "var(--watch-gutter)",
					width: 260,
					maxWidth: "calc(100vw - 2 * var(--watch-gutter))",
					maxHeight: `calc(100dvh - ${PROFILE_MENU_TOP + PROFILE_MENU_BOTTOM_GAP}px - var(--safe-top) - var(--safe-bottom))`,
					overflowY: "auto",
					overscrollBehavior: "contain",
				}}
			>
				{profile && (
					<div className="flex items-center gap-3 px-4 py-3 border-b border-border mb-1">
						<ProfileAvatar
							avatar={profile.avatar}
							color={profile.color}
							size={36}
						/>
						<p className="font-semibold truncate">{profile.name}</p>
					</div>
				)}
				<button
					type="button"
					onClick={() => go("/watch/profiles")}
					className={itemClass}
					data-spatial-default
					autoFocus
				>
					<ArrowLeftRight className="w-5 h-5" />
					Switch profile
				</button>
				<div className="watch-menu-phone">
					{browseLinks.map((link) => (
						<button
							key={link.href}
							type="button"
							onClick={() => go(link.href)}
							className={itemClass}
						>
							<link.icon className="w-5 h-5" />
							{link.label}
						</button>
					))}
				</div>
				{!kids && (
					<button
						type="button"
						onClick={() => go("/watch/profiles?manage=1")}
						className={itemClass}
					>
						<Settings2 className="w-5 h-5" />
						Manage profiles
					</button>
				)}
				{DISCOVERY_MENU.map((entry) => (
					<button
						key={entry.href}
						type="button"
						onClick={() => go(entry.href)}
						className={itemClass}
					>
						<entry.icon className="w-5 h-5" />
						{entry.label}
					</button>
				))}
				<button
					type="button"
					onClick={() => go("/watch/bookmarks")}
					className={itemClass}
				>
					<BookMarked className="w-5 h-5" />
					Bookmarks
				</button>
				<button
					type="button"
					onClick={() => go("/watch/clips")}
					className={itemClass}
				>
					<Scissors className="w-5 h-5" />
					Clips
				</button>
				<button
					type="button"
					onClick={() => go("/watch/parties")}
					className={itemClass}
				>
					<Users className="w-5 h-5" />
					Watch parties
				</button>
				{canDownloadToDevice && (
					<button
						type="button"
						onClick={() => go("/offline")}
						className={itemClass}
					>
						<HardDriveDownload className="w-5 h-5" />
						On this device
					</button>
				)}
				<button
					type="button"
					onClick={() => go("/watch/tv-app")}
					className={itemClass}
				>
					<Tv className="w-5 h-5" />
					TV app
				</button>
				{!kids && (
					<button
						type="button"
						onClick={() => {
							leaveWatchMode();
							go("/");
						}}
						className={itemClass}
					>
						<LayoutDashboard className="w-5 h-5" />
						Back to Manage
					</button>
				)}
			</div>
		</div>
	);
}

export default function WatchTopBar({
	pathname,
	profile,
}: {
	pathname: string;
	profile: ViewerProfile | null;
}) {
	const [menuOpen, setMenuOpen] = useState(false);
	const searching = isCurrent(pathname, "/watch/search");
	const browseLinks = useBrowseLinks();
	const [header, setHeader] = useState<HTMLElement | null>(null);
	const scrolled = useScrolled(header);

	return (
		<header
			ref={setHeader}
			className="fixed top-0 left-0 right-0 z-30"
			style={{
				background: scrolled ? BAR_SCROLLED : BAR_AT_TOP,
				paddingTop: "var(--safe-top)",
			}}
		>
			<style>{TOP_BAR_CSS}</style>
			<div
				className="flex items-center gap-2 h-16"
				style={{ paddingInline: "var(--watch-gutter)" }}
			>
				<Link
					href="/watch"
					className="watch-focus text-2xl font-bold logo-gradient rounded mr-2"
					style={{
						background:
							"linear-gradient(to right, #fafafa, #3b82f6)",
						WebkitBackgroundClip: "text",
						backgroundClip: "text",
					}}
				>
					Kinora
				</Link>
				<nav
					aria-label="Watch"
					className="flex items-center gap-1 min-w-0 flex-1"
				>
					{[HOME_LINK, ...browseLinks].map((link) => {
						const current = isCurrent(pathname, link.href);
						const browse = link !== HOME_LINK;
						return (
							<Link
								key={link.href}
								href={link.href}
								aria-current={current ? "page" : undefined}
								aria-label={link.label}
								title={link.label}
								className={`${browse ? "watch-bar-browse " : ""}${linkClass(current)}`}
							>
								<link.icon className="w-5 h-5" />
								<span className="watch-bar-label">
									{link.label}
								</span>
							</Link>
						);
					})}
					<Link
						href="/watch/search"
						aria-current={searching ? "page" : undefined}
						aria-label="Search"
						className={`watch-bar-search watch-focus ml-2 flex items-center gap-3 px-3 py-2 rounded-lg border transition min-w-0 ${
							searching
								? "bg-white/15 border-white/20 text-white"
								: "bg-white/10 border-white/10 text-white/70 hover:text-white"
						}`}
					>
						<Search className="w-5 h-5 flex-shrink-0" />
						<span className="watch-bar-search-text truncate">
							Search movies, shows and music
						</span>
					</Link>
				</nav>
				<div className="flex items-center gap-1 flex-shrink-0">
					{DISCOVERY_LINKS.map((link) => {
						const current = isCurrent(pathname, link.href);
						return (
							<Link
								key={link.href}
								href={link.href}
								aria-current={current ? "page" : undefined}
								aria-label={link.label}
								title={link.label}
								className={`watch-bar-discovery ${linkClass(current)}`}
							>
								<link.icon className="w-5 h-5" />
								<span className="watch-bar-discovery-label">
									{link.label}
								</span>
							</Link>
						);
					})}
					<WatchRemoteControls />
				</div>
				<button
					type="button"
					onClick={() => setMenuOpen(true)}
					className="watch-focus flex items-center gap-2 p-1 rounded-lg hover:bg-white/10 transition cursor-pointer"
					aria-label={profile ? `Profile ${profile.name}` : "Profile"}
					aria-haspopup="dialog"
					aria-expanded={menuOpen}
				>
					<ProfileAvatar
						avatar={profile?.avatar ?? "user"}
						color={profile?.color ?? "#3b82f6"}
						size={36}
					/>
				</button>
			</div>
			{menuOpen && (
				<ProfileMenu
					profile={profile}
					onClose={() => setMenuOpen(false)}
				/>
			)}
		</header>
	);
}
