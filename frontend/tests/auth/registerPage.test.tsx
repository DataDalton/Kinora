import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, test, vi } from "vitest";

const { post, get, storeTokens } = vi.hoisted(() => ({
	post: vi.fn(),
	get: vi.fn(),
	storeTokens: vi.fn(),
}));

vi.mock("next/navigation", () => ({
	useRouter: () => ({ push: vi.fn() }),
	useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/components/HolographicGrid", () => ({ default: () => null }));
vi.mock("@/components/TwoFactorSettings", () => ({ default: () => null }));
vi.mock("@/hooks/useAccountRules", () => ({
	useAccountRules: () => undefined,
}));
vi.mock("@/lib/api", () => ({
	api: { post, get, put: vi.fn() },
	default: { post, get },
	storeTokens,
}));

import RegisterPage from "@/app/register/page";

describe("register page", () => {
	test("announces the new session so the navigation shows without a reload", async () => {
		get.mockImplementation((url: string) =>
			Promise.resolve({
				data: url.includes("registration-status")
					? { enabled: true }
					: { is_setup_complete: false, is_admin: true },
			}),
		);
		post.mockImplementation((url: string) =>
			Promise.resolve({
				data:
					url === "/auth/login"
						? { access_token: "access", refresh_token: "refresh" }
						: {},
			}),
		);
		const onLogin = vi.fn();
		window.addEventListener("auth:login", onLogin);

		render(<RegisterPage />);
		fireEvent.change(await screen.findByLabelText("Username"), {
			target: { value: "admin" },
		});
		fireEvent.change(screen.getByLabelText("Password"), {
			target: { value: "a long password" },
		});
		fireEvent.change(screen.getByPlaceholderText("Confirm your password"), {
			target: { value: "a long password" },
		});
		fireEvent.submit(screen.getByLabelText("Username").closest("form")!);

		await waitFor(() => expect(onLogin).toHaveBeenCalledTimes(1));
		expect(storeTokens).toHaveBeenCalledWith("access", "refresh");
		window.removeEventListener("auth:login", onLogin);
	});
});
