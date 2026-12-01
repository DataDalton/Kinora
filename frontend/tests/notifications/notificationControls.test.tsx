import { fireEvent, screen } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import NotificationsPage from "@/app/notifications/page";
import NotificationBell from "@/components/NotificationBell";
import { renderWithClient } from "../renderWithClient";

const NOTIFICATION = {
	id: 3,
	type: "system",
	severity: "info",
	title: "Shared alert",
	message: null,
	read: true,
	url: "/",
	created_at: "2026-01-01T00:00:00Z",
};

vi.mock("@/lib/api/notifications", () => ({
	listNotifications: vi.fn(async () => ({
		notifications: [NOTIFICATION],
		total: 1,
		unread: 0,
	})),
	getUnreadCount: vi.fn(async () => 0),
	markNotificationRead: vi.fn(),
	markAllNotificationsRead: vi.fn(),
	deleteNotification: vi.fn(),
	clearReadNotifications: vi.fn(),
}));

// The permissions the signed in user holds, set per test.
const granted = new Set<string>();
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({
		hasPermission: (permission: string) => granted.has(permission),
	}),
}));

beforeEach(() => {
	granted.clear();
	granted.add("system.downloads");
});

describe("notifications page", () => {
	test("hides delete and clear from a downloads holder", async () => {
		renderWithClient(<NotificationsPage />);
		expect(await screen.findByText("Shared alert")).toBeTruthy();
		expect(screen.getByText("Mark all read")).toBeTruthy();
		expect(screen.queryByText("Clear read")).toBeNull();
		expect(screen.queryByTitle("Delete")).toBeNull();
	});

	test("shows delete and clear to an administrator", async () => {
		granted.add("system.admin");
		renderWithClient(<NotificationsPage />);
		expect(await screen.findByText("Shared alert")).toBeTruthy();
		expect(screen.getByText("Clear read")).toBeTruthy();
		expect(screen.getByTitle("Delete")).toBeTruthy();
	});
});

describe("notification bell", () => {
	async function openBell() {
		renderWithClient(<NotificationBell />);
		fireEvent.click(screen.getAllByRole("button")[0]);
		expect(await screen.findByText("Shared alert")).toBeTruthy();
	}

	test("hides delete from a downloads holder", async () => {
		await openBell();
		expect(screen.queryByTitle("Delete")).toBeNull();
	});

	test("shows delete to an administrator", async () => {
		granted.add("system.admin");
		await openBell();
		expect(screen.getByTitle("Delete")).toBeTruthy();
	});
});
