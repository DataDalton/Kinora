import type { ToastApi, ToastOptions } from "@/components/toast/types";
import type { AppNotification } from "@/types/notifications";

// The backend sends each live notification with the page a click opens and, for the
// types that also appear as a toast, how that toast behaves. A notification without a
// toast policy stays in the bell only.
interface ToastPolicy {
	persistent: boolean;
	sound: boolean;
	media: boolean;
}

interface LiveNotificationFields {
	url: string;
	toast: ToastPolicy | null;
}

export function showNotificationToast(
	notification: AppNotification,
	toast: ToastApi,
	navigate: (href: string) => void,
) {
	const { url, toast: policy } = notification;
	if (!policy) return;

	const poster = notification.data?.poster;
	const options: ToastOptions = {
		description: notification.message ?? undefined,
		persistent: policy.persistent,
		sound: policy.sound,
		media: policy.media
			? { poster: typeof poster === "string" ? poster : null }
			: undefined,
		actions: [
			{ label: "View", primary: true, onClick: () => navigate(url) },
		],
	};
	toast.show(notification.severity, notification.title, options);
}

// Recently shown notification ids, shared by every open tab through localStorage.
const SHOWN_KEY = "kinora-shown-notifications";
const SHOWN_LIMIT = 50;
// A hidden tab waits this long before claiming, so the tab being looked at wins.
const HIDDEN_TAB_DELAY_MS = 1_500;

function claimInStorage(id: number): boolean {
	try {
		const shown: number[] = JSON.parse(
			localStorage.getItem(SHOWN_KEY) ?? "[]",
		);
		if (shown.includes(id)) return false;
		localStorage.setItem(
			SHOWN_KEY,
			JSON.stringify([...shown, id].slice(-SHOWN_LIMIT)),
		);
		return true;
	} catch {
		// Storage blocked. Showing it in every tab beats not showing it at all.
		return true;
	}
}

// Resolves true in exactly one open tab per notification. The Web Locks API makes the
// read and write of the shared list one step, so two tabs cannot both claim it.
export async function claimNotification(id: number): Promise<boolean> {
	if (document.hidden) {
		await new Promise((resolve) =>
			setTimeout(resolve, HIDDEN_TAB_DELAY_MS),
		);
	}
	if (navigator.locks) {
		return navigator.locks.request("kinora-notification-claims", () =>
			claimInStorage(id),
		);
	}
	return claimInStorage(id);
}
