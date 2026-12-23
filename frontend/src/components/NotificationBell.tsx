"use client";

import { useState, useRef, useEffect, useLayoutEffect } from "react";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { Bell, Check, Trash2 } from "lucide-react";
import { listNotifications, getUnreadCount } from "@/lib/api/notifications";
import { useNotificationActions } from "@/hooks/useNotificationActions";
import { SEVERITY_DOT_CLASSES } from "@/lib/notificationSeverity";
import { relativeTime } from "@/lib/format";
import { usePermissions } from "@/contexts/PermissionContext";
import { useShellCovered } from "@/lib/shellCover";

// The width of the notification panel, and the space it keeps from the edge of the screen.
const PANEL_WIDTH = 320;
const PANEL_EDGE_GAP = 8;

export default function NotificationBell() {
	// Notifications are shared by every user, so only administrators delete them.
	const { hasPermission } = usePermissions();
	const canDelete = hasPermission("system.admin");
	const [open, setOpen] = useState(false);
	const ref = useRef<HTMLDivElement>(null);
	// How far the panel is moved left so it stays on screen. The bell sits at the right
	// edge of the phone header, where a panel opening to the right would run off it.
	const [panelShift, setPanelShift] = useState(0);
	useLayoutEffect(() => {
		if (!open || !ref.current) return;
		const place = () => {
			if (!ref.current) return;
			const viewportWidth = document.documentElement.clientWidth;
			const panelWidth = Math.min(
				PANEL_WIDTH,
				viewportWidth - 2 * PANEL_EDGE_GAP,
			);
			const left = ref.current.getBoundingClientRect().left;
			const overflow =
				left + panelWidth - (viewportWidth - PANEL_EDGE_GAP);
			setPanelShift(
				Math.max(0, Math.min(overflow, left - PANEL_EDGE_GAP)),
			);
		};
		place();
		window.addEventListener("resize", place);
		return () => window.removeEventListener("resize", place);
	}, [open]);

	// The player and Watch mode cover the bell, so it stops fetching until they close.
	const covered = useShellCovered();

	// The realtime WebSocket refreshes this instantly. The interval is a fallback
	// for when the socket is disconnected.
	const { data: unread } = useQuery({
		queryKey: ["notif-unread"],
		queryFn: getUnreadCount,
		refetchInterval: 60000,
		enabled: !covered,
	});

	const { data, isLoading, isError } = useQuery({
		queryKey: ["notif-list"],
		queryFn: () => listNotifications(false, 20),
		enabled: open && !covered,
	});

	useEffect(() => {
		const handler = (e: MouseEvent) => {
			if (ref.current && !ref.current.contains(e.target as Node))
				setOpen(false);
		};
		document.addEventListener("mousedown", handler);
		return () => document.removeEventListener("mousedown", handler);
	}, []);

	const {
		markRead,
		markAllRead,
		remove,
		open: openNotification,
	} = useNotificationActions();
	const unreadCount = unread ?? 0;
	const notifications = data?.notifications ?? [];

	return (
		<div className="relative" ref={ref}>
			<button
				onClick={() => setOpen((o) => !o)}
				className="relative p-2 rounded-lg hover:bg-accent transition cursor-pointer"
				aria-label="Notifications"
				title="Notifications"
			>
				<Bell className="w-5 h-5" />
				{unreadCount > 0 && (
					<span className="absolute -top-1 -right-1 bg-red-500 text-white text-xs rounded-full h-4 min-w-4 px-1 flex items-center justify-center font-medium">
						{unreadCount > 9 ? "9+" : unreadCount}
					</span>
				)}
			</button>

			{open && (
				<div
					className="absolute top-full mt-2 z-[70] bg-card text-card-foreground rounded-lg shadow-2xl border border-border"
					style={{
						left: -panelShift,
						width: PANEL_WIDTH,
						maxWidth: `calc(100vw - ${2 * PANEL_EDGE_GAP}px)`,
					}}
				>
					<div className="flex items-center justify-between px-4 py-3 border-b border-border">
						<span className="font-semibold text-sm">
							Notifications
						</span>
						{unreadCount > 0 && (
							<button
								onClick={() => markAllRead.mutate()}
								className="text-xs text-primary hover:underline cursor-pointer"
							>
								Mark all read
							</button>
						)}
					</div>

					<div className="max-h-96 overflow-y-auto">
						{notifications.length === 0 ? (
							<p className="px-4 py-8 text-center text-sm text-muted-foreground">
								{isLoading
									? "Loading..."
									: isError
										? "Notifications could not be loaded"
										: "No notifications"}
							</p>
						) : (
							notifications.map((n) => (
								<div
									key={n.id}
									className={`flex gap-2 px-4 py-3 border-b border-border/50 hover:bg-accent/40 ${
										n.read ? "opacity-60" : ""
									}`}
								>
									<span
										className={`w-2 h-2 rounded-full mt-1.5 flex-shrink-0 ${SEVERITY_DOT_CLASSES[n.severity]}`}
									/>
									<button
										type="button"
										onClick={() => {
											openNotification(n);
											setOpen(false);
										}}
										className="flex-1 min-w-0 text-left cursor-pointer"
									>
										<p className="text-sm font-medium">
											{n.title}
										</p>
										{n.message && (
											<p className="text-xs text-muted-foreground mt-0.5">
												{n.message}
											</p>
										)}
										<p className="text-xs text-muted-foreground mt-1">
											{relativeTime(n.created_at)}
										</p>
									</button>
									<div className="flex flex-col gap-1">
										{!n.read && (
											<button
												onClick={() =>
													markRead.mutate(n.id)
												}
												className="p-1 rounded hover:bg-accent cursor-pointer"
												title="Mark read"
												aria-label="Mark read"
											>
												<Check className="w-3.5 h-3.5" />
											</button>
										)}
										{canDelete && (
											<button
												onClick={() =>
													remove.mutate(n.id)
												}
												className="p-1 rounded hover:bg-destructive/10 hover:text-destructive cursor-pointer"
												title="Delete"
												aria-label="Delete"
											>
												<Trash2 className="w-3.5 h-3.5" />
											</button>
										)}
									</div>
								</div>
							))
						)}
					</div>

					<Link
						href="/notifications"
						onClick={() => setOpen(false)}
						className="block px-4 py-3 text-center text-sm text-primary hover:bg-accent/40 border-t border-border cursor-pointer"
					>
						View all
					</Link>
				</div>
			)}
		</div>
	);
}
