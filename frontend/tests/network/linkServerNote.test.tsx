import { screen } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import { renderWithClient } from "../renderWithClient";

const { get, params, permissions } = vi.hoisted(() => ({
	get: vi.fn(),
	params: { value: new URLSearchParams("code=CDFG2346") },
	permissions: { admin: false },
}));

vi.mock("next/navigation", () => ({
	useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
	useSearchParams: () => params.value,
}));
vi.mock("@/lib/api", () => ({
	api: { get, post: vi.fn() },
	default: { get, post: vi.fn() },
	storeTokens: vi.fn(),
}));
vi.mock("@/contexts/PermissionContext", () => ({
	useOptionalPermissions: () => ({
		hasPermission: (permission: string) =>
			permissions.admin && permission === "system.admin",
	}),
}));

import LinkPage from "@/app/link/page";

function serve(publicAddress: string | null) {
	get.mockImplementation((url: string) => {
		if (url === "/profiles") return Promise.resolve({ data: [] });
		if (url === "/server/identity")
			return Promise.resolve({
				data: {
					serverId: "0b6f3c1e-2a4d-4e5f-8a9b-1c2d3e4f5a6b",
					name: "Living Room",
					version: "1.0.0",
					localAddresses: ["https://192.168.1.20"],
					publicAddress,
				},
			});
		return Promise.resolve({
			data: {
				userCode: "CDFG2346",
				deviceName: "Samsung TV",
				browser: "Kinora",
				os: "Android TV",
				ipAddress: null,
				createdAt: new Date().toISOString(),
				expiresAt: new Date(Date.now() + 600000).toISOString(),
				approvalBlockedReason: null,
			},
		});
	});
}

describe("approve page server note", () => {
	beforeEach(() => {
		get.mockReset();
		permissions.admin = false;
	});

	test("names the server and the public address the TV also uses", async () => {
		serve("https://watch.example.com");
		renderWithClient(<LinkPage />);
		expect(await screen.findByText("Signs in to Living Room")).toBeTruthy();
		expect(
			screen.getByText(
				/Away from home it also uses https:\/\/watch\.example\.com/,
			),
		).toBeTruthy();
	});

	test("links administrators to the Network settings when no public address is set", async () => {
		permissions.admin = true;
		serve(null);
		renderWithClient(<LinkPage />);
		expect(
			await screen.findByText(
				/reaches this server on the home network only/,
			),
		).toBeTruthy();
		const link = screen.getByRole("link", { name: "Set a public address" });
		expect(link.getAttribute("href")).toBe("/settings?section=network");
	});

	test("shows no settings link to other users", async () => {
		serve(null);
		renderWithClient(<LinkPage />);
		expect(
			await screen.findByText(
				/reaches this server on the home network only/,
			),
		).toBeTruthy();
		expect(
			screen.queryByRole("link", { name: "Set a public address" }),
		).toBeNull();
	});
});
