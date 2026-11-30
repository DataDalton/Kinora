export type NotificationSeverity = "info" | "success" | "warning" | "error";

export interface AppNotification {
	id: number;
	type: string;
	severity: NotificationSeverity;
	title: string;
	message: string | null;
	data: Record<string, unknown> | null;
	read: boolean;
	created_at: string;
	// The page a click opens, built by the backend.
	url: string;
	// How the notification shows as a toast, or null when it never does.
	toast: { persistent: boolean; sound: boolean; media: boolean } | null;
}

export interface NotificationsResponse {
	notifications: AppNotification[];
	total: number;
	unread: number;
}
