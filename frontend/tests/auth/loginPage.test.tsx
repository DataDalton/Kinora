import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";

const { post, get } = vi.hoisted(() => ({ post: vi.fn(), get: vi.fn() }));

vi.mock("next/navigation", () => ({
	useRouter: () => ({ push: vi.fn() }),
	useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/components/HolographicGrid", () => ({ default: () => null }));
vi.mock("@/lib/api", () => ({
	api: { post, get },
	default: { post, get },
	storeTokens: vi.fn(),
}));

import LoginPage from "@/app/login/page";

function failure(status: number, detail: unknown) {
	return Object.assign(new Error("failed"), {
		response: { status, data: { detail } },
	});
}

async function submitLogin() {
	render(<LoginPage />);
	fireEvent.change(await screen.findByLabelText("Username"), {
		target: { value: "someone" },
	});
	fireEvent.change(screen.getByLabelText("Password"), {
		target: { value: "wrong" },
	});
	fireEvent.submit(screen.getByLabelText("Username").closest("form")!);
}

describe("login page errors", () => {
	beforeEach(() => {
		get.mockImplementation((url: string) =>
			Promise.resolve({
				data: url.includes("registration") ? { enabled: true } : [],
			}),
		);
	});

	test("shows the lockout message of a rate limited sign-in", async () => {
		const lockout =
			"Too many failed sign-in attempts. Try again in 15 minutes.";
		post.mockImplementation((url: string) =>
			Promise.reject(
				url === "/auth/forward-auth"
					? failure(401, "Not signed in")
					: failure(429, lockout),
			),
		);
		await submitLogin();
		expect(await screen.findByText(lockout)).toBeTruthy();
	});

	test("renders a validation error list as text", async () => {
		post.mockImplementation((url: string) =>
			Promise.reject(
				url === "/auth/forward-auth"
					? failure(401, "Not signed in")
					: failure(422, [{ msg: "Field required" }]),
			),
		);
		await submitLogin();
		expect(await screen.findByText("Field required")).toBeTruthy();
	});
});
