import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

const { post, get, storeTokens, push } = vi.hoisted(() => ({
	post: vi.fn(),
	get: vi.fn(),
	storeTokens: vi.fn(),
	push: vi.fn(),
}));

vi.mock("next/navigation", () => ({
	useRouter: () => ({ push }),
	useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/components/HolographicGrid", () => ({ default: () => null }));
vi.mock("@/lib/api", () => ({
	api: { post, get },
	default: { post, get },
	storeTokens,
}));

import PhoneSignIn from "@/app/login/PhoneSignIn";
import LoginPage from "@/app/login/page";

function link(userCode: string, expiresIn = 600) {
	return {
		deviceCode: `device-${userCode}`,
		userCode,
		deviceName: "Samsung TV",
		verificationUrl: "http://kinora.test/link",
		verificationUrlComplete: `http://kinora.test/link?code=${userCode}`,
		qrCode: "data:image/png;base64,AAAA",
		expiresIn,
		interval: 5,
	};
}

function pollAnswer(status: string, extra: object = {}) {
	return {
		data: {
			status,
			interval: 5,
			accessToken: null,
			refreshToken: null,
			...extra,
		},
	};
}

async function advance(seconds: number) {
	await act(async () => {
		await vi.advanceTimersByTimeAsync(seconds * 1000);
	});
}

function pollCalls() {
	return post.mock.calls.filter(([url]) => url === "/auth/device/poll");
}

function startCalls() {
	return post.mock.calls.filter(([url]) => url === "/auth/device/start");
}

describe("sign in with your phone", () => {
	beforeEach(() => {
		vi.useFakeTimers();
		post.mockReset();
		get.mockReset();
	});
	afterEach(() => {
		vi.useRealTimers();
	});

	test("shows the QR code, the code and the countdown, then signs in once approved", async () => {
		const answers = [
			pollAnswer("pending"),
			pollAnswer("approved", {
				accessToken: "access",
				refreshToken: "refresh",
			}),
		];
		post.mockImplementation((url: string) =>
			url === "/auth/device/start"
				? Promise.resolve({ data: link("CDFG2346") })
				: Promise.resolve(answers.shift()),
		);
		const onSignedIn = vi.fn();
		render(<PhoneSignIn onSignedIn={onSignedIn} onCancel={vi.fn()} />);
		await advance(0);

		expect(screen.getByText("CDFG-2346")).toBeTruthy();
		expect(
			screen
				.getByAltText("QR code that opens the sign-in approval page")
				.getAttribute("src"),
		).toBe("data:image/png;base64,AAAA");
		expect(screen.getByText("http://kinora.test/link")).toBeTruthy();
		expect(screen.getByText("Code expires in 10:00")).toBeTruthy();

		await advance(5);
		expect(pollCalls()).toHaveLength(1);
		expect(pollCalls()[0][1]).toEqual({ deviceCode: "device-CDFG2346" });
		expect(screen.getByText("Code expires in 9:55")).toBeTruthy();
		expect(onSignedIn).not.toHaveBeenCalled();

		await advance(5);
		expect(onSignedIn).toHaveBeenCalledWith("access", "refresh");
	});

	test("starts a new code by itself when the old one expires", async () => {
		const codes = ["CDFG2346", "HJKM7899"];
		post.mockImplementation((url: string) =>
			url === "/auth/device/start"
				? Promise.resolve({ data: link(codes.shift()!, 12) })
				: Promise.resolve(pollAnswer("pending")),
		);
		render(<PhoneSignIn onSignedIn={vi.fn()} onCancel={vi.fn()} />);
		await advance(0);
		expect(screen.getByText("CDFG-2346")).toBeTruthy();

		await advance(13);
		expect(startCalls()).toHaveLength(2);
		expect(screen.getByText("HJKM-7899")).toBeTruthy();
		expect(screen.queryByText("CDFG-2346")).toBeNull();
	});

	test("shows a denial and gets a new code on request", async () => {
		post.mockImplementation((url: string) =>
			url === "/auth/device/start"
				? Promise.resolve({ data: link("CDFG2346") })
				: Promise.resolve(pollAnswer("denied")),
		);
		render(<PhoneSignIn onSignedIn={vi.fn()} onCancel={vi.fn()} />);
		await advance(5);
		expect(
			screen.getByText("The sign-in was denied on the phone."),
		).toBeTruthy();

		await advance(30);
		expect(pollCalls()).toHaveLength(1);

		fireEvent.click(screen.getByText("Get a new code"));
		await advance(0);
		expect(startCalls()).toHaveLength(2);
	});

	test("waits longer after a slow_down answer", async () => {
		post.mockImplementation((url: string) =>
			url === "/auth/device/start"
				? Promise.resolve({ data: link("CDFG2346") })
				: Promise.resolve(
						pollCalls().length === 1
							? pollAnswer("slow_down")
							: pollAnswer("pending"),
					),
		);
		render(<PhoneSignIn onSignedIn={vi.fn()} onCancel={vi.fn()} />);
		await advance(5);
		expect(pollCalls()).toHaveLength(1);
		await advance(9);
		expect(pollCalls()).toHaveLength(1);
		await advance(1);
		expect(pollCalls()).toHaveLength(2);
	});
});

describe("login page phone sign-in", () => {
	beforeEach(() => {
		post.mockReset();
		get.mockReset();
		storeTokens.mockReset();
		push.mockReset();
		get.mockImplementation((url: string) =>
			Promise.resolve({
				data: url.includes("registration") ? { enabled: true } : [],
			}),
		);
		post.mockImplementation((url: string) => {
			if (url === "/auth/forward-auth")
				return Promise.reject(
					Object.assign(new Error("failed"), {
						response: { status: 401, data: {} },
					}),
				);
			if (url === "/auth/device/start")
				// No wait between polls, so the approval arrives at once.
				return Promise.resolve({
					data: { ...link("CDFG2346"), interval: 0 },
				});
			return Promise.resolve(
				pollAnswer("approved", {
					accessToken: "tv-access",
					refreshToken: "tv-refresh",
				}),
			);
		});
	});
	afterEach(() => {
		vi.useRealTimers();
	});

	test("opens the QR code and stores the tokens once the phone approves", async () => {
		render(<LoginPage />);
		fireEvent.click(await screen.findByText("Sign in with your phone"));
		expect(await screen.findByText("CDFG-2346")).toBeTruthy();
		expect(
			screen.getByRole("heading", { name: "Sign in with your phone" }),
		).toBeTruthy();

		await vi.waitFor(() =>
			expect(storeTokens).toHaveBeenCalledWith("tv-access", "tv-refresh"),
		);
		expect(push).toHaveBeenCalledWith("/");

		fireEvent.click(screen.getByText("Sign in with a password"));
		expect(screen.getByLabelText("Username")).toBeTruthy();
	});
});
