import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import type { AxiosAdapter, InternalAxiosRequestConfig } from "axios";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import SignedInDevices from "@/components/SignedInDevices";
import { api } from "@/lib/api";
import {
	listSessions,
	logoutSession,
	revokeOtherSessions,
	revokeSession,
	type UserSession,
} from "@/lib/api/sessions";
import { renderWithClient } from "../renderWithClient";

const NOW = new Date().toISOString();

const SESSIONS: UserSession[] = [
	{
		id: "current-id",
		deviceName: "Windows computer",
		browser: "Chrome",
		os: "Windows",
		ipAddress: "10.0.0.2",
		kind: "browser",
		createdAt: NOW,
		lastSeenAt: NOW,
		current: true,
	},
	{
		id: "phone-id",
		deviceName: "iPhone",
		browser: "Safari",
		os: "iOS",
		ipAddress: null,
		kind: "browser",
		createdAt: NOW,
		lastSeenAt: NOW,
		current: false,
	},
	{
		id: "tablet-id",
		deviceName: "Android tablet",
		browser: "Firefox",
		os: "Android",
		ipAddress: null,
		kind: "browser",
		createdAt: NOW,
		lastSeenAt: NOW,
		current: false,
	},
];

vi.mock("@/lib/api/sessions", async (importOriginal) => {
	const original =
		await importOriginal<typeof import("@/lib/api/sessions")>();
	return {
		...original,
		listSessions: vi.fn(),
		revokeSession: vi.fn(async () => {}),
		revokeOtherSessions: vi.fn(async () => 2),
	};
});

beforeEach(() => {
	vi.mocked(listSessions).mockResolvedValue(SESSIONS);
});

describe("signed-in devices", () => {
	test("lists each device and marks this one without a sign-out button", async () => {
		renderWithClient(<SignedInDevices />);
		const current = (await screen.findByText("This device")).closest("li")!;
		expect(within(current).getByText("Windows computer")).toBeTruthy();
		expect(within(current).getByText(/Chrome on Windows/)).toBeTruthy();
		expect(within(current).queryByText("Sign out")).toBeNull();

		const phone = screen.getByText("iPhone").closest("li")!;
		expect(within(phone).getByText("Safari on iOS")).toBeTruthy();
		expect(within(phone).getByText(/Last active/)).toBeTruthy();
		expect(within(phone).getByText("Sign out")).toBeTruthy();
	});

	test("signs out one device after confirming", async () => {
		renderWithClient(<SignedInDevices />);
		const phone = (await screen.findByText("iPhone")).closest("li")!;
		fireEvent.click(within(phone).getByText("Sign out"));
		expect(vi.mocked(revokeSession)).not.toHaveBeenCalled();

		// The confirmation renders after the rows, so its button is the last one.
		const buttons = screen.getAllByRole("button", { name: "Sign out" });
		fireEvent.click(buttons[buttons.length - 1]);
		await waitFor(() =>
			expect(vi.mocked(revokeSession)).toHaveBeenCalledWith("phone-id"),
		);
		expect(await screen.findByText("Signed out iPhone")).toBeTruthy();
	});

	test("signs out every other device after confirming", async () => {
		renderWithClient(<SignedInDevices />);
		fireEvent.click(await screen.findByText("Sign out all other devices"));
		expect(screen.getByText(/2 devices will be signed out/)).toBeTruthy();
		fireEvent.click(screen.getByRole("button", { name: "Sign out all" }));
		await waitFor(() =>
			expect(vi.mocked(revokeOtherSessions)).toHaveBeenCalledTimes(1),
		);
		expect(
			await screen.findByText("Signed out 2 other devices"),
		).toBeTruthy();
	});

	test("cancelling the confirmation signs nothing out", async () => {
		renderWithClient(<SignedInDevices />);
		fireEvent.click(await screen.findByText("Sign out all other devices"));
		fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
		expect(screen.queryByText(/devices will be signed out/)).toBeNull();
		expect(vi.mocked(revokeOtherSessions)).not.toHaveBeenCalled();
	});

	test("hides sign out all when this is the only device", async () => {
		vi.mocked(listSessions).mockResolvedValue([SESSIONS[0]]);
		renderWithClient(<SignedInDevices />);
		expect(await screen.findByText("This device")).toBeTruthy();
		expect(screen.queryByText("Sign out all other devices")).toBeNull();
	});
});

describe("logout request", () => {
	const originalAdapter = api.defaults.adapter;
	let sent: InternalAxiosRequestConfig[] = [];

	beforeEach(() => {
		sent = [];
		api.defaults.adapter = (async (config: InternalAxiosRequestConfig) => {
			sent.push(config);
			return {
				data: "",
				status: 204,
				statusText: "",
				headers: {},
				config,
			};
		}) as AxiosAdapter;
	});

	afterEach(() => {
		api.defaults.adapter = originalAdapter;
	});

	test("posts the refresh token so an expired access token still ends the session", async () => {
		await logoutSession("refresh-1");
		expect(sent).toHaveLength(1);
		expect(sent[0].method).toBe("post");
		expect(sent[0].url).toBe("/auth/logout");
		expect(JSON.parse(sent[0].data)).toEqual({
			refresh_token: "refresh-1",
		});
	});

	test("posts an empty body without a refresh token", async () => {
		await logoutSession(null);
		expect(JSON.parse(sent[0].data)).toEqual({});
	});
});
