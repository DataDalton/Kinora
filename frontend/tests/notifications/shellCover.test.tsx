import { act, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import NotificationBell from "@/components/NotificationBell";
import { getUnreadCount } from "@/lib/api/notifications";
import { addShellCover } from "@/lib/shellCover";
import { renderWithClient } from "../renderWithClient";

vi.mock("next/navigation", () => ({
	useRouter: () => ({ push: vi.fn() }),
}));
vi.mock("@/lib/api/notifications", () => ({
	listNotifications: vi.fn(async () => ({
		notifications: [],
		total: 0,
		unread: 0,
	})),
	getUnreadCount: vi.fn(async () => 0),
	markNotificationRead: vi.fn(),
	markAllNotificationsRead: vi.fn(),
	deleteNotification: vi.fn(),
	clearReadNotifications: vi.fn(),
}));

vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({ hasPermission: () => false }),
}));

const unreadCount = vi.mocked(getUnreadCount);

beforeEach(() => {
	unreadCount.mockClear();
});

describe("shell cover", () => {
	test("the bell does not fetch while a full-screen route covers it", async () => {
		const removeCover = addShellCover();
		try {
			renderWithClient(<NotificationBell />);
			await act(async () => {
				await new Promise((resolve) => setTimeout(resolve, 20));
			});
			expect(unreadCount).not.toHaveBeenCalled();
		} finally {
			act(() => removeCover());
		}
		await waitFor(() => expect(unreadCount).toHaveBeenCalledTimes(1));
	});

	test("covers stack, so the bell waits for the last one to close", async () => {
		const removeFirst = addShellCover();
		const removeSecond = addShellCover();
		renderWithClient(<NotificationBell />);
		act(() => removeFirst());
		// Removing the same cover twice has no effect.
		act(() => removeFirst());
		await act(async () => {
			await new Promise((resolve) => setTimeout(resolve, 20));
		});
		expect(unreadCount).not.toHaveBeenCalled();
		act(() => removeSecond());
		await waitFor(() => expect(unreadCount).toHaveBeenCalledTimes(1));
	});
});
