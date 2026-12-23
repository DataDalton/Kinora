import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import {
	clearReadNotifications,
	deleteNotification,
	markAllNotificationsRead,
	markNotificationRead,
} from "@/lib/api/notifications";
import type { AppNotification } from "@/types/notifications";

const NOTIFICATIONS_PATH = "/notifications";

// Reading, opening and deleting notifications, shared by the bell and the notifications page.
export function useNotificationActions() {
	const queryClient = useQueryClient();
	const router = useRouter();
	const onSuccess = () => {
		for (const queryKey of [
			"notif-unread",
			"notif-list",
			"notifications-page",
		])
			queryClient.invalidateQueries({ queryKey: [queryKey] });
	};
	const markRead = useMutation({
		meta: { errorTitle: "Couldn't mark the notification as read" },
		mutationFn: (id: number) => markNotificationRead(id),
		onSuccess,
	});
	const markAllRead = useMutation({
		meta: { errorTitle: "Couldn't mark the notifications as read" },
		mutationFn: () => markAllNotificationsRead(),
		onSuccess,
	});
	const remove = useMutation({
		meta: { errorTitle: "Couldn't delete the notification" },
		mutationFn: (id: number) => deleteNotification(id),
		onSuccess,
	});
	const clearRead = useMutation({
		meta: { errorTitle: "Couldn't clear the notifications" },
		mutationFn: () => clearReadNotifications(),
		onSuccess,
	});

	// Marks a notification read and goes to the page it is about, when it has one.
	const open = (notification: AppNotification) => {
		if (!notification.read) markRead.mutate(notification.id);
		if (opensPage(notification)) router.push(notification.url);
	};

	return { markRead, markAllRead, remove, clearRead, open };
}

// Notifications about nothing in particular point at the notifications page itself.
export function opensPage(notification: AppNotification): boolean {
	return !!notification.url && notification.url !== NOTIFICATIONS_PATH;
}
