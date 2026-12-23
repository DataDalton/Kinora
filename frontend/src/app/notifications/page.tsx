"use client";

import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Check, Trash2, CheckCheck, Eraser } from "lucide-react";
import PageHeader from "@/components/PageHeader";
import { pageWidthClass } from "@/lib/pageLayout";
import { listNotifications } from "@/lib/api/notifications";
import { useNotificationActions } from "@/hooks/useNotificationActions";
import { LoadError } from "@/components/ListState";
import { SEVERITY_DOT_CLASSES } from "@/lib/notificationSeverity";
import { usePermissions } from "@/contexts/PermissionContext";

const PAGE_SIZE = 50;

export default function NotificationsPage() {
	// Notifications are shared by every user, so only administrators delete or clear them.
	const { hasPermission } = usePermissions();
	const canDelete = hasPermission("system.admin");

	const [page, setPage] = useState(1);
	const { data, isLoading, isError, error, isFetching, refetch } = useQuery({
		queryKey: ["notifications-page", page],
		queryFn: () =>
			listNotifications(false, PAGE_SIZE, (page - 1) * PAGE_SIZE),
		refetchInterval: 30000,
		placeholderData: keepPreviousData,
	});
	const total = data?.total ?? 0;
	const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));
	// Clearing notifications can leave the open page past the last one.
	if (data && page > totalPages) setPage(totalPages);

	const { markRead, markAllRead, remove, clearRead, open } =
		useNotificationActions();

	const notifications = data?.notifications ?? [];

	return (
		<div className="min-h-screen">
			<PageHeader
				title="Notifications"
				description="Download, seeding, and VPN activity"
				gradientFrom="blue-600/10"
				gradientVia="cyan-600/10"
				gradientTo="teal-600/10"
				width="wide"
			/>

			<div className={`${pageWidthClass("wide")} py-8`}>
				{notifications.length > 0 && (
					<div className="flex justify-end gap-2 mb-6">
						<button
							onClick={() => markAllRead.mutate()}
							className="flex items-center gap-2 px-4 py-2 rounded-lg border border-border hover:bg-accent transition text-sm cursor-pointer"
						>
							<CheckCheck className="w-4 h-4" /> Mark all read
						</button>
						{canDelete && (
							<button
								onClick={() => clearRead.mutate()}
								className="flex items-center gap-2 px-4 py-2 rounded-lg border border-border hover:bg-accent transition text-sm cursor-pointer"
							>
								<Eraser className="w-4 h-4" /> Clear read
							</button>
						)}
					</div>
				)}

				{isLoading ? (
					<div className="text-center py-12">
						Loading notifications...
					</div>
				) : isError && !data ? (
					<LoadError
						what="your notifications"
						error={error}
						onRetry={() => refetch()}
						isRetrying={isFetching}
					/>
				) : notifications.length === 0 ? (
					<div className="bg-card rounded-lg shadow p-12 text-center">
						<h2 className="text-xl font-bold mb-2">
							No notifications
						</h2>
						<p className="text-muted-foreground">
							Auto-recovery, VPN, validation, and port-change
							events appear here.
						</p>
					</div>
				) : (
					<div className="space-y-2">
						{notifications.map((n) => (
							<div
								key={n.id}
								className={`flex gap-3 bg-card text-card-foreground rounded-lg shadow p-4 hover:bg-accent/40 ${
									n.read ? "opacity-60" : ""
								}`}
							>
								<span
									className={`w-2.5 h-2.5 rounded-full mt-1.5 flex-shrink-0 ${SEVERITY_DOT_CLASSES[n.severity]}`}
								/>
								<button
									type="button"
									onClick={() => open(n)}
									className="flex-1 min-w-0 text-left cursor-pointer"
								>
									<p className="font-medium text-sm">
										{n.title}
									</p>
									{n.message && (
										<p className="text-sm text-muted-foreground mt-0.5">
											{n.message}
										</p>
									)}
									<p className="text-xs text-muted-foreground mt-1">
										{new Date(
											n.created_at,
										).toLocaleString()}
									</p>
								</button>
								<div className="flex items-start gap-1">
									{!n.read && (
										<button
											onClick={() =>
												markRead.mutate(n.id)
											}
											className="p-1.5 rounded hover:bg-accent cursor-pointer"
											title="Mark read"
											aria-label="Mark read"
										>
											<Check className="w-4 h-4" />
										</button>
									)}
									{canDelete && (
										<button
											onClick={() => remove.mutate(n.id)}
											className="p-1.5 rounded hover:bg-destructive/10 hover:text-destructive cursor-pointer"
											title="Delete"
											aria-label="Delete"
										>
											<Trash2 className="w-4 h-4" />
										</button>
									)}
								</div>
							</div>
						))}
					</div>
				)}

				{totalPages > 1 && (
					<div className="mt-8 flex flex-col items-center gap-2">
						<div className="flex justify-center gap-2">
							<button
								onClick={() => setPage(page - 1)}
								disabled={page === 1}
								className="px-4 py-2 bg-card border border-border text-foreground rounded-lg disabled:opacity-50 hover:bg-accent transition cursor-pointer"
							>
								Previous
							</button>
							<span className="px-4 py-2 text-muted-foreground">
								Page {page} of {totalPages}
							</span>
							<button
								onClick={() => setPage(page + 1)}
								disabled={page >= totalPages}
								className="px-4 py-2 bg-card border border-border text-foreground rounded-lg disabled:opacity-50 hover:bg-accent transition cursor-pointer"
							>
								Next
							</button>
						</div>
						<span className="text-sm text-muted-foreground">
							Showing {notifications.length} of {total}{" "}
							notifications
						</span>
					</div>
				)}
			</div>
		</div>
	);
}
