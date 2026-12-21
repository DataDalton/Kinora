"use client";

import Image from "next/image";
import Link from "next/link";
import { useRouter, usePathname } from "next/navigation";
import { useState, useEffect, useRef } from "react";
import { useIsHydrated } from "@/lib/useIsHydrated";
import { useShellCovered } from "@/lib/shellCover";
import {
	LogOut,
	ChevronLeft,
	ChevronRight,
	Search,
	Plus,
	LayoutDashboard,
	Activity,
	CalendarDays,
	Compass,
	Settings,
	FileVideo,
	Wrench,
	Inbox,
	Download,
	Menu,
	MonitorPlay,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { useSidebar } from "@/contexts/SidebarContext";
import { usePermissions } from "@/contexts/PermissionContext";
import { getRequestCounts } from "@/lib/api/requests";
import { logoutSession } from "@/lib/api/sessions";
import { api } from "@/lib/api";
import { SCOPE_ICONS, useMediaTypes } from "@/lib/mediaTypes";
import { matchesPath, openPaths, signInPaths } from "@/lib/openPaths";
import NotificationBell from "./NotificationBell";
import KidsProfileLock from "./watch/KidsProfileLock";
import { withCleanup } from "@/lib/withCleanup";

interface NavLink {
	href: string;
	label: string;
	icon: LucideIcon;
	visible: boolean;
	badge?: number;
}

// Sections shown in the phone tab bar, beside its More button.
const TAB_BAR_LINKS = 4;

export default function Navigation() {
	const router = useRouter();
	const pathname = usePathname();
	const { collapsed, toggleCollapsed } = useSidebar();
	const {
		canView,
		canApproveRequests,
		canRequestMedia,
		hasAnyPermission,
		hasPermission,
		loading: permissionsLoading,
		user,
	} = usePermissions();
	const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
	const mounted = useIsHydrated();
	const [searchQuery, setSearchQuery] = useState("");
	const [searchResults, setSearchResults] = useState<any[]>([]);
	const [showDropdown, setShowDropdown] = useState(false);
	const [isSearching, setIsSearching] = useState(false);
	const searchRef = useRef<HTMLDivElement>(null);
	// The player and Watch mode cover this bar, so its polling pauses until they close.
	const covered = useShellCovered();

	// The bar shows only with a session and never on open pages, so the library list is
	// fetched only then. Open pages such as a shared clip are viewed without an account.
	const hasSession =
		mounted &&
		document.cookie
			.split("; ")
			.some((row) => row.startsWith("access_token="));
	const showsBar = hasSession && !matchesPath(pathname, openPaths);

	// The phone tab bar is fixed to the bottom edge. This mark on the root element lets the
	// stylesheet reserve its height under the page, the music bar and pop-up messages.
	const tabBarShown = showsBar && !covered && !signInPaths.includes(pathname);
	useEffect(() => {
		const root = document.documentElement;
		if (tabBarShown) root.dataset.tabbar = "";
		else delete root.dataset.tabbar;
		return () => {
			delete root.dataset.tabbar;
		};
	}, [tabBarShown]);

	// Escape closes the phone menu, which is also how the back gesture closes it.
	useEffect(() => {
		if (!mobileMenuOpen) return;
		const onKeyDown = (event: KeyboardEvent) => {
			if (event.key === "Escape") setMobileMenuOpen(false);
		};
		document.addEventListener("keydown", onKeyDown);
		return () => document.removeEventListener("keydown", onKeyDown);
	}, [mobileMenuOpen]);

	// One link per media library, from the scopes the backend serves.
	const { data: mediaCatalog } = useMediaTypes(showsBar);
	const libraryScopes = mediaCatalog?.scopes ?? [];
	const libraryLinks = libraryScopes.map((scope) => ({
		href: scope.path,
		label: scope.label,
		icon: SCOPE_ICONS[scope.id],
		visible: permissionsLoading || canView(scope.id),
	}));

	// Permission checks for navigation visibility (only valid after permissions loaded)
	const hasAnyApprovePermission = !permissionsLoading && canApproveRequests;
	const hasAnyRequestOrApprovePermission =
		!permissionsLoading && (canRequestMedia || canApproveRequests);
	const hasAnySystemPermission =
		!permissionsLoading &&
		hasAnyPermission(
			"system.admin",
			"system.settings",
			"system.users",
			"system.logs",
		);

	// Fetch pending request counts for badge display
	const { data: requestCounts } = useQuery({
		queryKey: ["request-counts"],
		queryFn: getRequestCounts,
		refetchInterval: 30000,
		enabled: !permissionsLoading && hasAnyApprovePermission && !covered,
	});

	useEffect(() => {
		const handleClickOutside = (event: MouseEvent) => {
			if (
				searchRef.current &&
				!searchRef.current.contains(event.target as Node)
			) {
				setShowDropdown(false);
			}
		};

		document.addEventListener("mousedown", handleClickOutside);
		return () =>
			document.removeEventListener("mousedown", handleClickOutside);
	}, []);

	useEffect(() => {
		// Aborted when the query changes, so a slow response for an older query never
		// replaces the results for the current one.
		const controller = new AbortController();
		const searchLibrary = async () => {
			if (searchQuery.trim().length < 2) {
				setSearchResults([]);
				setShowDropdown(false);
				setIsSearching(false);
				return;
			}

			setIsSearching(true);
			await withCleanup(
				async () => {
					try {
						const response = await api.get("/library-search", {
							params: { query: searchQuery, limit: 5 },
							signal: controller.signal,
						});
						if (controller.signal.aborted) return;

						// Transform results to match existing format
						const results = response.data.map((item: any) => ({
							...item,
							title: item.title,
							name:
								item.media_type === "artist"
									? item.title
									: undefined,
						}));

						setSearchResults(results);
						setShowDropdown(true);
					} catch (error) {
						if (controller.signal.aborted) return;
						console.error("Search error:", error);
						setSearchResults([]);
					}
				},
				() => {
					if (!controller.signal.aborted) setIsSearching(false);
				},
			);
		};

		const debounce = setTimeout(searchLibrary, 300);
		return () => {
			clearTimeout(debounce);
			controller.abort();
		};
	}, [searchQuery]);

	// Ends this device's session on the server first. A failed request still signs out
	// locally, because the cookies are cleared either way.
	const handleLogout = async () => {
		const refreshToken =
			document.cookie
				.split("; ")
				.find((entry) => entry.startsWith("refresh_token="))
				?.slice("refresh_token=".length) || null;
		try {
			await logoutSession(refreshToken);
		} catch {
			// The server may be unreachable or the session already ended.
		}
		document.cookie = "access_token=; path=/; max-age=0";
		document.cookie = "refresh_token=; path=/; max-age=0";
		router.push("/login");
	};

	const isActive = (path: string) => pathname === path;

	// Build navigation sections with permission-based visibility
	// While loading, show all items; after loaded, filter by permissions
	const navSections: { label: string; links: NavLink[] }[] = [
		{
			label: "General",
			links: [
				{
					href: "/",
					label: "Dashboard",
					icon: LayoutDashboard,
					visible: true,
				},
				{
					href: "/activity",
					label: "Activity",
					icon: Activity,
					visible: true,
				},
				{
					href: "/calendar",
					label: "Calendar",
					icon: CalendarDays,
					visible:
						permissionsLoading ||
						libraryScopes.some((scope) => canView(scope.id)),
				},
				{
					href: "/downloads",
					label: "Downloads",
					icon: Download,
					visible:
						permissionsLoading || hasPermission("system.downloads"),
				},
			],
		},
		{
			label: "Media",
			links: [
				...libraryLinks,
				{
					href: "/requests",
					label: "Requests",
					icon: Inbox,
					visible:
						permissionsLoading || hasAnyRequestOrApprovePermission,
					badge:
						hasAnyApprovePermission && requestCounts?.pending
							? requestCounts.pending
							: undefined,
				},
			],
		},
		{
			label: "Discovery",
			links: [
				{
					href: "/discover",
					label: "Discover",
					icon: Compass,
					visible: true,
				},
			],
		},
		{
			label: "Management",
			links: [
				{
					href: "/transcoding",
					label: "Transcoding",
					icon: Settings,
					visible:
						permissionsLoading || hasPermission("system.settings"),
				},
				{
					href: "/media-profiles",
					label: "Media Profiles",
					icon: FileVideo,
					visible:
						permissionsLoading || hasPermission("system.settings"),
				},
				{
					href: "/settings",
					label: "Settings",
					icon: Wrench,
					visible: permissionsLoading || hasAnySystemPermission,
				},
			],
		},
	]
		.map((section) => ({
			...section,
			links: section.links.filter((link) => link.visible),
		}))
		.filter((section) => section.links.length > 0);

	// The phone tab bar holds the sections opened most, in this order, and More opens the
	// full menu. A section the account cannot see gives its place to the next one.
	const visibleLinks = navSections.flatMap((section) => section.links);
	const tabLinks = [
		"/",
		...libraryLinks
			.filter((link) => link.visible)
			.slice(0, 2)
			.map((link) => link.href),
		"/downloads",
		"/requests",
		"/discover",
		"/calendar",
		"/activity",
	]
		.map((href) => visibleLinks.find((link) => link.href === href))
		.filter((link): link is NavLink => link !== undefined)
		.slice(0, TAB_BAR_LINKS);
	// A tab stays lit on the pages under it, such as a movie's own page under Movies.
	const isTabActive = (path: string) =>
		path === "/"
			? pathname === "/"
			: pathname === path || pathname.startsWith(`${path}/`);

	if (!mounted) return null;

	const token = document.cookie
		.split("; ")
		.find((row) => row.startsWith("access_token="));
	const isAuthPage = signInPaths.includes(pathname);

	if (!token || isAuthPage) return null;

	return (
		<>
			{/* Sends a kids profile back to Watch mode from manage pages. */}
			<KidsProfileLock pathname={pathname} />
			{/* Desktop Sidebar */}
			<aside
				className={`hidden md:flex flex-col fixed left-0 top-0 z-40 h-screen bg-background border-r-2 border-border transition-all duration-300 ${collapsed ? "w-20" : "w-64"}`}
			>
				{/* Logo and Collapse Button */}
				<div className="flex items-center justify-between p-4 border-b-2 border-border">
					{!collapsed && (
						<Link
							href="/"
							className="text-2xl font-bold logo-gradient"
						>
							Kinora
						</Link>
					)}
					{/* Collapsed, the three buttons stack, since side by side they are wider
					    than the bar. */}
					<div
						className={`flex gap-1 ${collapsed ? "flex-col items-center mx-auto" : "items-center ml-auto"}`}
					>
						<Link
							href="/watch"
							className="p-2 rounded-lg hover:bg-accent transition cursor-pointer"
							aria-label="Watch"
							title="Watch"
						>
							<MonitorPlay className="w-5 h-5" />
						</Link>
						{hasPermission("system.downloads") && (
							<NotificationBell />
						)}
						<button
							onClick={toggleCollapsed}
							className="p-2 rounded-lg hover:bg-accent transition cursor-pointer"
							aria-label="Toggle sidebar"
						>
							{collapsed ? (
								<ChevronRight className="w-5 h-5" />
							) : (
								<ChevronLeft className="w-5 h-5" />
							)}
						</button>
					</div>
				</div>

				{/* Global Search */}
				{!collapsed && (
					<div className="px-3 py-2 relative" ref={searchRef}>
						<div className="relative">
							<Search className="w-5 h-5 text-muted-foreground absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
							<input
								type="text"
								value={searchQuery}
								onChange={(e) => setSearchQuery(e.target.value)}
								onFocus={() =>
									searchQuery.length >= 2 &&
									setShowDropdown(true)
								}
								placeholder="Quick Search..."
								className="w-full pl-10 pr-4 py-3 rounded-lg bg-accent/50 border border-border hover:bg-accent hover:border-primary/30 focus:bg-accent focus:border-primary/30 focus:outline-none transition-all text-sm placeholder:text-muted-foreground"
							/>
						</div>

						{showDropdown && (
							<div className="absolute top-full left-3 right-3 mt-2 bg-background border border-border rounded-lg shadow-2xl z-50 max-h-96 overflow-y-auto">
								{isSearching ? (
									<div className="p-4 text-center text-sm text-muted-foreground">
										Searching...
									</div>
								) : searchResults.length > 0 ? (
									<>
										<div className="p-2">
											{searchResults.map((item) => {
												const getImageUrl = () => {
													if (
														item.media_type ===
														"artist"
													) {
														return (
															item.picture_medium ||
															item.picture ||
															"/placeholder-poster.svg"
														);
													}
													if (
														item.media_type ===
														"album"
													) {
														return (
															item.cover_medium ||
															item.cover ||
															"/placeholder-poster.svg"
														);
													}
													if (item.poster_path) {
														return `https://image.tmdb.org/t/p/w92${item.poster_path}`;
													}
													return null;
												};

												const getHref = () => {
													if (
														item.media_type ===
															"artist" ||
														item.media_type ===
															"album"
													) {
														return "/music";
													}
													if (
														item.media_type ===
														"movie"
													)
														return `/movies/${item.id}`;
													if (
														item.media_type ===
														"show"
													)
														return `/shows/${item.id}`;
													if (
														item.media_type ===
														"anime"
													)
														return `/anime/${item.id}`;
													return "/";
												};

												const imageUrl = getImageUrl();

												return (
													<Link
														key={`${item.media_type}-${item.id}`}
														href={getHref()}
														onClick={() => {
															setShowDropdown(
																false,
															);
															setSearchQuery("");
														}}
														className="flex items-center gap-3 p-2 rounded-lg hover:bg-accent transition"
													>
														{imageUrl && (
															<Image
																src={imageUrl}
																alt={
																	item.title ||
																	item.name
																}
																className={`object-cover rounded ${item.media_type === "artist" ? "w-10 h-10" : "w-10 h-14"}`}
																width={40}
																height={56}
															/>
														)}
														<div className="flex-1 min-w-0">
															<p className="font-medium text-sm truncate">
																{item.title ||
																	item.name}
															</p>
															<p className="text-xs text-muted-foreground capitalize">
																{
																	item.media_type
																}
															</p>
														</div>
													</Link>
												);
											})}
										</div>
										<div className="border-t border-border p-2">
											<button
												onClick={() => {
													router.push(
														`/search?q=${encodeURIComponent(searchQuery)}`,
													);
													setShowDropdown(false);
													setSearchQuery("");
												}}
												className="w-full flex items-center justify-center gap-2 p-2 rounded-lg hover:bg-accent transition text-sm text-primary cursor-pointer"
											>
												<Plus className="w-4 h-4" />
												<span>Add new media</span>
											</button>
										</div>
									</>
								) : searchQuery.length >= 2 ? (
									<div className="p-4">
										<p className="text-sm text-muted-foreground text-center mb-3">
											No items found in library
										</p>
										<button
											onClick={() => {
												router.push(
													`/search?q=${encodeURIComponent(searchQuery)}`,
												);
												setShowDropdown(false);
												setSearchQuery("");
											}}
											className="w-full flex items-center justify-center gap-2 p-2 rounded-lg hover:bg-accent transition text-sm text-primary cursor-pointer"
										>
											<Plus className="w-4 h-4" />
											<span>
												Search for "{searchQuery}" to
												add
											</span>
										</button>
									</div>
								) : null}
							</div>
						)}
					</div>
				)}

				{/* Navigation Links */}
				<nav className="flex-1 overflow-y-auto py-4">
					<div className="space-y-6 px-3">
						{navSections.map((section) => (
							<div key={section.label}>
								{!collapsed && (
									<h3 className="px-4 mb-2 text-xs font-semibold text-muted-foreground uppercase tracking-wider">
										{section.label}
									</h3>
								)}
								<div className="space-y-1">
									{section.links.map((link) => (
										<Link
											key={link.href}
											href={link.href}
											className={`relative flex items-center gap-3 px-4 py-3 rounded-lg transition-all ${
												isActive(link.href)
													? "bg-primary text-primary-foreground shadow-lg shadow-primary/50"
													: "text-foreground/70 hover:text-foreground hover:bg-accent/70"
											}`}
											title={
												collapsed
													? link.label
													: undefined
											}
										>
											<div className="relative">
												<link.icon className="w-5 h-5" />
												{collapsed &&
													link.badge !== undefined &&
													link.badge > 0 && (
														<span className="absolute -top-2 -right-2 bg-red-500 text-white text-xs rounded-full h-4 w-4 flex items-center justify-center font-medium">
															{link.badge > 9
																? "9+"
																: link.badge}
														</span>
													)}
											</div>
											{!collapsed && (
												<>
													<span className="font-medium">
														{link.label}
													</span>
													{link.badge !== undefined &&
														link.badge > 0 && (
															<span className="ml-auto bg-red-500 text-white text-xs rounded-full h-5 min-w-5 px-1.5 flex items-center justify-center font-medium">
																{link.badge > 99
																	? "99+"
																	: link.badge}
															</span>
														)}
												</>
											)}
										</Link>
									))}
								</div>
							</div>
						))}
					</div>
				</nav>

				{/* Bottom Section - User */}
				<div className="border-t-2 border-border p-3 space-y-2">
					{user && !collapsed && (
						<Link
							href="/profile"
							className="block mx-2 p-3 rounded-xl bg-gradient-to-br from-primary/10 to-primary/5 border border-primary/20 shadow-sm hover:shadow-md hover:from-primary/15 hover:to-primary/10 transition-all cursor-pointer"
						>
							<div className="flex items-center gap-3">
								<div className="flex-shrink-0 w-10 h-10 rounded-full bg-primary/20 flex items-center justify-center">
									<span className="text-lg font-bold text-primary">
										{user.username?.charAt(0).toUpperCase()}
									</span>
								</div>
								<div className="flex-1 min-w-0">
									<p className="text-sm font-semibold text-foreground truncate">
										{user.username}
									</p>
									{user.groups?.[0] ? (
										<span
											className="inline-flex items-center px-2 py-0.5 rounded-md text-xs font-medium border"
											style={{
												backgroundColor: `${user.groups[0].color}20`,
												color: user.groups[0].color,
												borderColor: `${user.groups[0].color}50`,
											}}
										>
											{user.groups[0].displayName}
										</span>
									) : (
										<span className="inline-flex items-center px-2 py-0.5 rounded-md text-xs font-medium bg-muted text-muted-foreground border border-border">
											User
										</span>
									)}
								</div>
							</div>
						</Link>
					)}

					<button
						onClick={handleLogout}
						className="flex items-center gap-3 px-3 py-3 rounded-lg hover:bg-destructive/10 text-destructive transition w-full cursor-pointer"
						title={collapsed ? "Logout" : undefined}
					>
						<LogOut className="w-5 h-5" />
						{!collapsed && (
							<span className="text-sm font-medium">Logout</span>
						)}
					</button>
				</div>
			</aside>

			{/* Mobile Top Nav */}
			<nav
				className="md:hidden bg-background text-card-foreground shadow-lg border-b-2 border-border fixed top-0 left-0 right-0 z-50"
				style={{
					paddingTop: "var(--safe-top)",
					paddingLeft: "var(--safe-left)",
					paddingRight: "var(--safe-right)",
				}}
			>
				<div className="flex justify-between items-center h-16 px-4">
					<Link href="/" className="text-xl font-bold logo-gradient">
						Kinora
					</Link>

					<div className="flex items-center gap-1">
						<Link
							href="/watch"
							className="p-2 rounded-md hover:bg-accent cursor-pointer"
							aria-label="Watch"
							title="Watch"
						>
							<MonitorPlay className="w-6 h-6" />
						</Link>
						{hasPermission("system.downloads") && (
							<NotificationBell />
						)}
						<button
							onClick={() => setMobileMenuOpen(!mobileMenuOpen)}
							className="p-2 rounded-md hover:bg-accent cursor-pointer"
							aria-label={
								mobileMenuOpen ? "Close menu" : "Open menu"
							}
							aria-expanded={mobileMenuOpen}
						>
							<svg
								className="w-6 h-6"
								fill="none"
								stroke="currentColor"
								viewBox="0 0 24 24"
							>
								{mobileMenuOpen ? (
									<path
										strokeLinecap="round"
										strokeLinejoin="round"
										strokeWidth={2}
										d="M6 18L18 6M6 6l12 12"
									/>
								) : (
									<path
										strokeLinecap="round"
										strokeLinejoin="round"
										strokeWidth={2}
										d="M4 6h16M4 12h16M4 18h16"
									/>
								)}
							</svg>
						</button>
					</div>
				</div>

				{/* Mobile Menu */}
				{mobileMenuOpen && (
					<div
						data-back-closes
						className="border-t-2 border-border bg-background"
					>
						{/* Sized to the visible screen, so the last items are reachable while the
						    browser's own bars are showing. */}
						<div
							className="px-2 pt-2 pb-3 space-y-4 max-h-[calc(100vh-4rem)] overflow-y-auto"
							style={{
								maxHeight:
									"calc(100dvh - 4rem - var(--safe-top) - var(--tabbar))",
								paddingBottom:
									"calc(0.75rem + var(--safe-bottom))",
								overscrollBehavior: "contain",
							}}
						>
							{navSections.map((section) => (
								<div key={section.label}>
									<h3 className="px-3 mb-2 text-xs font-semibold text-muted-foreground uppercase tracking-wider">
										{section.label}
									</h3>
									<div className="space-y-1">
										{section.links.map((link) => (
											<Link
												key={link.href}
												href={link.href}
												onClick={() =>
													setMobileMenuOpen(false)
												}
												className={`flex items-center gap-3 px-3 py-3 rounded-lg transition ${
													isActive(link.href)
														? "bg-primary text-primary-foreground"
														: "text-muted-foreground hover:bg-accent hover:text-foreground"
												}`}
											>
												<link.icon className="w-5 h-5" />
												<span className="font-medium">
													{link.label}
												</span>
												{link.badge !== undefined &&
													link.badge > 0 && (
														<span className="ml-auto bg-red-500 text-white text-xs rounded-full h-5 min-w-5 px-1.5 flex items-center justify-center font-medium">
															{link.badge > 99
																? "99+"
																: link.badge}
														</span>
													)}
											</Link>
										))}
									</div>
								</div>
							))}
							<div className="pt-4 border-t-2 border-border space-y-2">
								{user && (
									<Link
										href="/profile"
										onClick={() => setMobileMenuOpen(false)}
										className="block mx-2 p-3 rounded-xl bg-gradient-to-br from-primary/10 to-primary/5 border border-primary/20 shadow-sm hover:shadow-md hover:from-primary/15 hover:to-primary/10 transition-all"
									>
										<div className="flex items-center gap-3">
											<div className="flex-shrink-0 w-10 h-10 rounded-full bg-primary/20 flex items-center justify-center">
												<span className="text-lg font-bold text-primary">
													{user.username
														?.charAt(0)
														.toUpperCase()}
												</span>
											</div>
											<div className="flex-1 min-w-0">
												<p className="text-sm font-semibold text-foreground truncate">
													{user.username}
												</p>
												{user.groups?.[0] ? (
													<span
														className="inline-flex items-center px-2 py-0.5 rounded-md text-xs font-medium border"
														style={{
															backgroundColor: `${user.groups[0].color}20`,
															color: user
																.groups[0]
																.color,
															borderColor: `${user.groups[0].color}50`,
														}}
													>
														{
															user.groups[0]
																.displayName
														}
													</span>
												) : (
													<span className="inline-flex items-center px-2 py-0.5 rounded-md text-xs font-medium bg-muted text-muted-foreground border border-border">
														User
													</span>
												)}
											</div>
										</div>
									</Link>
								)}
								<button
									onClick={() => {
										setMobileMenuOpen(false);
										handleLogout();
									}}
									className="w-full flex items-center gap-3 px-3 py-3 rounded-lg hover:bg-destructive/10 text-destructive cursor-pointer"
								>
									<LogOut className="w-5 h-5" />
									<span className="font-medium">Logout</span>
								</button>
							</div>
						</div>
					</div>
				)}
			</nav>

			{/* Phone tab bar */}
			<nav
				aria-label="Main sections"
				className="md:hidden fixed bottom-0 left-0 right-0 z-40 bg-background text-card-foreground border-t-2 border-border"
				style={{
					paddingBottom: "var(--safe-bottom)",
					paddingLeft: "var(--safe-left)",
					paddingRight: "var(--safe-right)",
				}}
			>
				<div className="flex" style={{ height: "3.5rem" }}>
					{tabLinks.map((link) => {
						const active =
							!mobileMenuOpen && isTabActive(link.href);
						return (
							<Link
								key={link.href}
								href={link.href}
								onClick={() => setMobileMenuOpen(false)}
								aria-current={active ? "page" : undefined}
								className={`flex-1 min-w-0 flex flex-col items-center justify-center gap-1 transition ${
									active
										? "text-primary"
										: "text-muted-foreground hover:text-foreground"
								}`}
							>
								<span className="relative">
									<link.icon className="w-5 h-5" />
									{link.badge !== undefined &&
										link.badge > 0 && (
											<span
												className="absolute bg-red-500 text-white rounded-full flex items-center justify-center font-medium"
												style={{
													top: -6,
													right: -10,
													minWidth: 16,
													height: 16,
													padding: "0 4px",
													fontSize: 10,
												}}
											>
												{link.badge > 99
													? "99+"
													: link.badge}
											</span>
										)}
								</span>
								<span
									className="font-medium truncate max-w-full px-1"
									style={{ fontSize: 11, lineHeight: 1 }}
								>
									{link.label}
								</span>
							</Link>
						);
					})}
					<button
						type="button"
						onClick={() => setMobileMenuOpen(!mobileMenuOpen)}
						aria-expanded={mobileMenuOpen}
						className={`flex-1 min-w-0 flex flex-col items-center justify-center gap-1 transition cursor-pointer ${
							mobileMenuOpen
								? "text-primary"
								: "text-muted-foreground hover:text-foreground"
						}`}
					>
						<Menu className="w-5 h-5" />
						<span
							className="font-medium"
							style={{ fontSize: 11, lineHeight: 1 }}
						>
							More
						</span>
					</button>
				</div>
			</nav>
		</>
	);
}
