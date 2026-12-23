import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import NotificationsPage from "@/app/notifications/page";
import NotificationBell from "@/components/NotificationBell";
import { renderWithClient } from "../renderWithClient";
import {
	listNotifications,
	markNotificationRead,
} from "@/lib/api/notifications";

const push = vi.hoisted(() => vi.fn());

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

vi.mock("next/navigation", () => ({
	useRouter: () => ({ push }),
}));
vi.mock("@/lib/api/notifications", () => ({
	listNotifications: vi.fn(async () => ({
		notifications: listed.current,
		total: listed.total,
		unread: 0,
	})),
	getUnreadCount: vi.fn(async () => 0),
	markNotificationRead: vi.fn(),
	markAllNotificationsRead: vi.fn(),
	deleteNotification: vi.fn(),
	clearReadNotifications: vi.fn(),
}));

// What the list answers, set per test.
const listed: { current: (typeof NOTIFICATION)[]; total: number } = {
	current: [NOTIFICATION],
	total: 1,
};

// The permissions the signed in user holds, set per test.
const granted = new Set<string>();
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({
		hasPermission: (permission: string) => granted.has(permission),
	}),
}));

beforeEach(() => {
	granted.clear();
	push.mockClear();
	vi.mocked(markNotificationRead).mockClear();
	listed.current = [NOTIFICATION];
	listed.total = 1;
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

describe("opening a notification", () => {
	const UNREAD = {
		...NOTIFICATION,
		id: 8,
		title: "Download finished",
		read: false,
		url: "/movies/4",
	};

	test("a row on the page marks it read and goes to what it is about", async () => {
		listed.current = [UNREAD];
		renderWithClient(<NotificationsPage />);
		fireEvent.click(await screen.findByText("Download finished"));
		await waitFor(() =>
			expect(markNotificationRead).toHaveBeenCalledWith(8),
		);
		expect(push).toHaveBeenCalledWith("/movies/4");
	});

	test("a row in the bell opens it too", async () => {
		listed.current = [UNREAD];
		renderWithClient(<NotificationBell />);
		fireEvent.click(screen.getAllByRole("button")[0]);
		fireEvent.click(await screen.findByText("Download finished"));
		expect(push).toHaveBeenCalledWith("/movies/4");
	});

	test("a notification about no page stays where it is", async () => {
		listed.current = [{ ...UNREAD, url: "/notifications" }];
		renderWithClient(<NotificationsPage />);
		fireEvent.click(await screen.findByText("Download finished"));
		await waitFor(() =>
			expect(markNotificationRead).toHaveBeenCalledWith(8),
		);
		expect(push).not.toHaveBeenCalled();
	});

	test("the page pages through all of them", async () => {
		listed.total = 120;
		renderWithClient(<NotificationsPage />);
		await screen.findByText("Shared alert");
		fireEvent.click(screen.getByText("Next"));
		await waitFor(() =>
			expect(listNotifications).toHaveBeenLastCalledWith(false, 50, 50),
		);
	});
});
