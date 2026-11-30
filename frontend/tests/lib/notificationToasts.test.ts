import { describe, expect, test, vi } from "vitest";
import type { ToastApi } from "@/components/toast/types";
import type { AppNotification } from "@/types/notifications";
import { showNotificationToast } from "@/lib/notificationToasts";
import { SEVERITY_DOT_CLASSES } from "@/lib/notificationSeverity";

function notification(fields: Record<string, unknown>): AppNotification {
	return {
		id: 1,
		type: "vpn_killswitch",
		severity: "error",
		title: "VPN kill switch engaged",
		message: null,
		data: {},
		read: false,
		created_at: "2026-11-29T00:00:00",
		...fields,
	} as AppNotification;
}

function fakeToast() {
	return { show: vi.fn() } as unknown as ToastApi & {
		show: ReturnType<typeof vi.fn>;
	};
}

describe("showNotificationToast", () => {
	test("opens the url the backend stored with the notification", () => {
		const toast = fakeToast();
		const navigate = vi.fn();
		showNotificationToast(
			notification({
				url: "/notifications",
				toast: { persistent: true, sound: true, media: false },
			}),
			toast,
			navigate,
		);
		const [, , options] = toast.show.mock.calls[0];
		expect(options.persistent).toBe(true);
		options.actions[0].onClick();
		expect(navigate).toHaveBeenCalledWith("/notifications");
	});

	test("shows nothing for a notification without a toast policy", () => {
		const toast = fakeToast();
		showNotificationToast(
			notification({
				type: "vpn_restored",
				url: "/downloads",
				toast: null,
			}),
			toast,
			vi.fn(),
		);
		expect(toast.show).not.toHaveBeenCalled();
	});

	test("uses the media layout when the policy asks for it", () => {
		const toast = fakeToast();
		showNotificationToast(
			notification({
				type: "new_download",
				severity: "info",
				url: "/movies/3",
				data: { poster: "/p.jpg" },
				toast: { persistent: false, sound: false, media: true },
			}),
			toast,
			vi.fn(),
		);
		const [, , options] = toast.show.mock.calls[0];
		expect(options.media).toEqual({ poster: "/p.jpg" });
	});
});

describe("SEVERITY_DOT_CLASSES", () => {
	test("has a color for every severity", () => {
		expect(Object.keys(SEVERITY_DOT_CLASSES).sort()).toEqual(
			["error", "info", "success", "warning"].sort(),
		);
	});
});
