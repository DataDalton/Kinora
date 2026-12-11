import { waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import Navigation from "@/components/Navigation";
import { renderWithClient } from "../renderWithClient";

// The page the sidebar renders on, set per test.
const address = vi.hoisted(() => ({ pathname: "/" }));

vi.mock("@/lib/api", () => {
	const client = { get: vi.fn(), post: vi.fn() };
	return { default: client, api: client };
});
vi.mock("next/navigation", () => ({
	useRouter: () => ({ push: vi.fn() }),
	usePathname: () => address.pathname,
}));
vi.mock("next/image", () => ({
	default: ({ alt }: { alt: string }) => <span>{alt}</span>,
}));
vi.mock("@/contexts/SidebarContext", () => ({
	useSidebar: () => ({ collapsed: false, toggleCollapsed: vi.fn() }),
}));
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({
		canView: () => true,
		canApproveRequests: false,
		canRequestMedia: false,
		hasAnyPermission: () => false,
		hasPermission: () => false,
		loading: false,
		user: { username: "viewer" },
	}),
}));
vi.mock("@/components/NotificationBell", () => ({ default: () => null }));

const get = vi.mocked(api.get);

function mediaTypeRequests() {
	return get.mock.calls.filter(([url]) => url === "/media-types/").length;
}

beforeEach(() => {
	get.mockReset();
	get.mockResolvedValue({ data: { scopes: [], media_types: [] } });
	document.cookie = "access_token=; path=/; max-age=0";
	address.pathname = "/";
});

describe("sidebar library list", () => {
	test("is fetched with a session", async () => {
		document.cookie = "access_token=test-token; path=/";
		renderWithClient(<Navigation />);
		await waitFor(() => expect(mediaTypeRequests()).toBe(1));
	});

	test("is not fetched without a session", async () => {
		renderWithClient(<Navigation />);
		await new Promise((resolve) => setTimeout(resolve, 50));
		expect(mediaTypeRequests()).toBe(0);
	});

	test.each(["/clip/abc", "/party/xyz"])(
		"is not fetched on the open page %s",
		async (pathname) => {
			document.cookie = "access_token=test-token; path=/";
			address.pathname = pathname;
			renderWithClient(<Navigation />);
			await new Promise((resolve) => setTimeout(resolve, 50));
			expect(mediaTypeRequests()).toBe(0);
		},
	);
});
