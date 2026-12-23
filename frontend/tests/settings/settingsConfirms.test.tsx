import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import SettingsPage from "@/app/settings/page";
import { api } from "@/lib/api";
import { renderWithClient } from "../renderWithClient";

const address = vi.hoisted(() => ({ search: new URLSearchParams() }));

vi.mock("next/navigation", () => ({
	useSearchParams: () => address.search,
	useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
	usePathname: () => "/settings",
}));
vi.mock("@/lib/api", () => {
	const client = {
		get: vi.fn(),
		post: vi.fn(async () => ({ data: {} })),
		put: vi.fn(async () => ({ data: { isActive: false } })),
		delete: vi.fn(async () => ({ data: {} })),
	};
	return { default: client, api: client };
});
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({
		isAdmin: true,
		hasPermission: () => true,
		canManage: () => true,
		user: { id: 1, username: "admin", groups: [] },
	}),
}));
vi.mock("@/components/toast/ToastProvider", () => ({
	useToast: () => ({ success: vi.fn(), error: vi.fn(), info: vi.fn() }),
}));
vi.mock("@/components/settings/UserInvitesCard", () => ({
	default: () => null,
}));

const user = (id: number, username: string, isActive: boolean) => ({
	id,
	username,
	isActive,
	groups: [],
	createdAt: "2026-01-01T00:00:00Z",
	updatedAt: "2026-01-01T00:00:00Z",
});
const setting = (key: string, label: string) => ({
	key,
	label,
	value: "abc",
	category: "api_keys",
	description: null,
	is_sensitive: false,
	value_type: "string",
});
let setupStatus = { is_setup_complete: true, is_finished: false };

beforeEach(() => {
	address.search = new URLSearchParams();
	setupStatus = { is_setup_complete: true, is_finished: false };
	vi.mocked(api.put).mockClear();
	vi.mocked(api.post).mockClear();
	vi.mocked(api.delete).mockClear();
	vi.mocked(api.get).mockImplementation(async (url: string) => {
		if (url === "/users")
			return {
				data: [
					user(1, "admin", true),
					user(2, "sam", true),
					user(3, "kim", false),
				],
			};
		if (url === "/settings")
			return {
				data: [
					{
						category: "api_keys",
						settings: [
							setting("tmdb_api_key", "TMDB Key"),
							setting("other_key", "Other Key"),
						],
					},
				],
			};
		if (url === "/setup/status") return { data: setupStatus };
		return { data: [] };
	});
});

const rowOf = (name: string) => within(screen.getByText(name).closest("tr")!);

describe("disabling a user", () => {
	test("has its own button and asks first", async () => {
		renderWithClient(<SettingsPage />);
		await screen.findByText("sam");
		fireEvent.click(rowOf("sam").getByRole("button", { name: "Disable" }));
		expect(api.put).not.toHaveBeenCalled();
		const dialog = within(await screen.findByRole("dialog"));
		fireEvent.click(dialog.getByRole("button", { name: "Disable" }));
		await waitFor(() =>
			expect(api.put).toHaveBeenCalledWith("/users/2/toggle-active"),
		);
	});

	test("enabling needs no question, and your own account has no button", async () => {
		renderWithClient(<SettingsPage />);
		await screen.findByText("kim");
		fireEvent.click(rowOf("kim").getByRole("button", { name: "Enable" }));
		await waitFor(() =>
			expect(api.put).toHaveBeenCalledWith("/users/3/toggle-active"),
		);
		expect(screen.queryByRole("dialog")).toBeNull();
		expect(
			rowOf("admin").queryByRole("button", { name: "Disable" }),
		).toBeNull();
	});
});

describe("api key settings", () => {
	async function openKeys() {
		address.search = new URLSearchParams({ section: "api-keys" });
		renderWithClient(<SettingsPage />);
		await screen.findByText("TMDB Key");
	}

	async function saveFirst(index: number) {
		fireEvent.click(screen.getAllByRole("button", { name: "Edit" })[index]);
		fireEvent.click(screen.getByRole("button", { name: "Save" }));
		await waitFor(() => expect(api.put).toHaveBeenCalled());
	}

	test("the reset question has a Reset button", async () => {
		await openKeys();
		fireEvent.click(screen.getAllByRole("button", { name: "Reset" })[1]);
		const dialog = within(await screen.findByRole("dialog"));
		expect(dialog.queryByRole("button", { name: "Delete" })).toBeNull();
		fireEvent.click(dialog.getByRole("button", { name: "Reset" }));
		await waitFor(() =>
			expect(api.delete).toHaveBeenCalledWith("/settings/other_key"),
		);
	});

	test("saving the TMDB key finishes setup when it was the last step", async () => {
		await openKeys();
		await saveFirst(0);
		await waitFor(() =>
			expect(api.post).toHaveBeenCalledWith("/setup/complete"),
		);
	});

	test.each([
		["another step is missing", false, false, 0],
		["setup is already finished", true, true, 0],
		["another key is saved", true, false, 1],
	])(
		"does not finish setup when %s",
		async (_reason, is_setup_complete, is_finished, index) => {
			setupStatus = { is_setup_complete, is_finished };
			await openKeys();
			await saveFirst(index);
			await new Promise((resolve) => setTimeout(resolve, 50));
			expect(api.post).not.toHaveBeenCalled();
		},
	);
});
