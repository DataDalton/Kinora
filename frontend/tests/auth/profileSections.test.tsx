import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import ProfilePage from "@/app/profile/page";
import { api } from "@/lib/api";
import { renderWithClient } from "../renderWithClient";

const address = vi.hoisted(() => ({ search: new URLSearchParams() }));
const push = vi.hoisted(() => vi.fn());

vi.mock("next/navigation", () => ({
	useSearchParams: () => address.search,
	useRouter: () => ({ push }),
}));
vi.mock("@/lib/api", () => {
	const client = {
		get: vi.fn(),
		post: vi.fn(),
		put: vi.fn(),
		delete: vi.fn(async () => ({ data: {} })),
	};
	return { default: client, api: client };
});
vi.mock("@/components/toast/ToastProvider", () => ({
	useToast: () => ({ success: vi.fn(), error: vi.fn(), info: vi.fn() }),
}));
vi.mock("@/components/TwoFactorSettings", () => ({
	default: () => <p>Two factor</p>,
}));
vi.mock("@/components/SignedInDevices", () => ({
	default: () => <p>Signed in devices</p>,
}));
vi.mock("@/components/NotificationPreferences", () => ({
	default: () => <p>Notification preferences</p>,
}));
vi.mock("@/components/PlaybackPreferences", () => ({
	default: () => <p>Playback preferences</p>,
}));
vi.mock("@/components/PushNotificationSettings", () => ({
	default: () => null,
}));
vi.mock("@/components/ScreenshotsGallery", () => ({
	default: () => <p>Screenshots gallery</p>,
}));

beforeEach(() => {
	address.search = new URLSearchParams();
	push.mockClear();
	vi.mocked(api.delete).mockClear();
	vi.mocked(api.get).mockImplementation(async (url: string) => {
		if (url === "/auth/me/auth-providers")
			return {
				data: [
					{
						id: 6,
						provider_type: "oidc",
						provider_name: "Keyring",
						last_used_at: "2026-01-01T00:00:00Z",
					},
				],
			};
		if (url === "/auth/oidc/providers") return { data: [] };
		return { data: { id: 1, username: "sam", createdAt: "2026-01-01" } };
	});
});

describe("profile sections", () => {
	test.each([
		["account", "Playback preferences"],
		["security", "Two factor"],
		["notifications", "Notification preferences"],
		["screenshots", "Screenshots gallery"],
	])("?section=%s opens that section", async (section, marker) => {
		address.search = new URLSearchParams({ section });
		renderWithClient(<ProfilePage />);
		expect(await screen.findByText(marker)).toBeTruthy();
	});

	test("choosing a section puts it in the address", async () => {
		renderWithClient(<ProfilePage />);
		fireEvent.click(
			await screen.findByRole("button", { name: "Security" }),
		);
		expect(push).toHaveBeenCalledWith("/profile?section=security", {
			scroll: false,
		});
	});

	test("Security lists the linked providers and unlinking asks first", async () => {
		address.search = new URLSearchParams({ section: "security" });
		renderWithClient(<ProfilePage />);
		expect(await screen.findByText("Keyring (OIDC)")).toBeTruthy();
		fireEvent.click(screen.getByRole("button", { name: "Unlink" }));
		expect(api.delete).not.toHaveBeenCalled();
		const dialog = within(await screen.findByRole("dialog"));
		fireEvent.click(dialog.getByRole("button", { name: "Unlink" }));
		await waitFor(() =>
			expect(api.delete).toHaveBeenCalledWith(
				"/auth/me/auth-providers/6",
			),
		);
		await waitFor(() =>
			expect(screen.queryByText("Keyring (OIDC)")).toBeNull(),
		);
	});
});
