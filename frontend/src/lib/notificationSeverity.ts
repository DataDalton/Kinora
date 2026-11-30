import type { NotificationSeverity } from "@/types/notifications";

// Dot color for each notification severity, shared by the bell and the notifications page.
export const SEVERITY_DOT_CLASSES: Record<NotificationSeverity, string> = {
	info: "bg-blue-500",
	success: "bg-green-500",
	warning: "bg-amber-500",
	error: "bg-red-500",
};
