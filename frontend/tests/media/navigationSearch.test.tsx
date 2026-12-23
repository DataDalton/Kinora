import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import Navigation from "@/components/Navigation";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => {
	const client = { get: vi.fn(), post: vi.fn() };
	return { default: client, api: client };
});
vi.mock("next/navigation", () => ({
	useRouter: () => ({ push: vi.fn() }),
	usePathname: () => "/",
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

// Library search answers held open until the test settles them, keyed by query.
const pending = new Map<string, (titles: string[]) => void>();

beforeEach(() => {
	// The sidebar renders only for a signed-in session.
	document.cookie = "access_token=test-token; path=/";
	get.mockReset();
	pending.clear();
	get.mockImplementation((url: string, config?: any) => {
		if (url === "/library-search") {
			return new Promise((resolve) => {
				pending.set(config.params.query, (titles) =>
					resolve({
						data: titles.map((title, index) => ({
							id: index + 1,
							title,
							media_type: "movie",
							poster_path: null,
						})),
					}),
				);
			});
		}
		if (url === "/media-types/")
			return Promise.resolve({ data: { scopes: [], media_types: [] } });
		return Promise.resolve({ data: {} });
	});
});

describe("library quick search", () => {
	test("a slow answer for an older query never replaces the newer results", async () => {
		renderWithClient(<Navigation />);
		const [input] =
			await screen.findAllByPlaceholderText("Quick Search...");

		fireEvent.change(input, { target: { value: "ol" } });
		await waitFor(() => expect(pending.has("ol")).toBe(true));
		fireEvent.change(input, { target: { value: "new" } });
		await waitFor(() => expect(pending.has("new")).toBe(true));

		await act(async () => pending.get("new")!(["Newer Result"]));
		await screen.findByText("Newer Result");
		await act(async () => pending.get("ol")!(["Older Result"]));

		expect(screen.queryByText("Older Result")).toBeNull();
		expect(screen.getByText("Newer Result")).toBeTruthy();
	});
});
