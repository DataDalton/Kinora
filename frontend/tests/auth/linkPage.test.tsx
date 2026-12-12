import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import { renderWithClient } from "../renderWithClient";

const { get, post, params } = vi.hoisted(() => ({
	get: vi.fn(),
	post: vi.fn(),
	params: { value: new URLSearchParams() },
}));

vi.mock("next/navigation", () => ({
	useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
	useSearchParams: () => params.value,
}));
vi.mock("@/lib/api", () => ({
	api: { get, post },
	default: { get, post },
	storeTokens: vi.fn(),
}));

import LinkPage from "@/app/link/page";
import { normalizeUserCode, formatUserCode } from "@/lib/api/deviceLinks";

function profile(overrides: Record<string, unknown>) {
	return {
		id: 1,
		name: "Sam",
		avatar: "star",
		color: "#3b82f6",
		hasPin: false,
		isKids: false,
		maxAge: null,
		dailyMinutes: null,
		bedtimeStart: null,
		bedtimeEnd: null,
		autoplayNext: true,
		startInWatchMode: false,
		audioLanguage: null,
		subtitleLanguage: null,
		active: false,
		...overrides,
	};
}

const PROFILES = [
	profile({ id: 1, name: "Sam", active: true }),
	profile({ id: 2, name: "Kid", isKids: true }),
	profile({ id: 3, name: "Locked", hasPin: true }),
];

function linkInfo(overrides: Record<string, unknown> = {}) {
	return {
		userCode: "CDFG2346",
		deviceName: "Samsung TV",
		browser: "Samsung Internet",
		os: "Linux",
		ipAddress: "10.0.0.5",
		createdAt: new Date().toISOString(),
		expiresAt: new Date(Date.now() + 600000).toISOString(),
		approvalBlockedReason: null,
		...overrides,
	};
}

function failure(status: number, detail: string) {
	return Object.assign(new Error(detail), {
		isAxiosError: true,
		response: { status, data: { detail }, headers: {} },
	});
}

function serve(info = linkInfo()) {
	get.mockImplementation((url: string) =>
		url === "/profiles"
			? Promise.resolve({ data: PROFILES })
			: url === "/auth/device/CDFG2346"
				? Promise.resolve({ data: info })
				: Promise.reject(
						failure(
							404,
							"That code is not valid or has expired. Check the code on the TV and try again.",
						),
					),
	);
}

describe("user code helpers", () => {
	test("keep only code characters and split the code in halves", () => {
		expect(normalizeUserCode("cdfg-2346")).toBe("CDFG2346");
		expect(normalizeUserCode("c0d1f g2346xyz")).toBe("CDFG2346");
		expect(formatUserCode("CDFG2346")).toBe("CDFG-2346");
		expect(formatUserCode("CDF")).toBe("CDF");
	});
});

describe("link page", () => {
	beforeEach(() => {
		get.mockReset();
		post.mockReset();
		params.value = new URLSearchParams();
	});

	test("enters a code with the keypad and the keyboard, then shows the device", async () => {
		serve();
		renderWithClient(<LinkPage />);
		const field = screen.getByLabelText(
			"Code shown on the TV",
		) as HTMLInputElement;
		const keypadKey = screen.getByRole("button", { name: "C" });
		expect(keypadKey.style.height).toBe("64px");

		fireEvent.click(keypadKey);
		fireEvent.click(screen.getByRole("button", { name: "D" }));
		keypadKey.focus();
		for (const key of ["f", "g", "2", "3", "4"]) {
			fireEvent.keyDown(document, { key });
		}
		expect(field.value).toBe("CDFG-234");
		expect(
			(
				screen.getByRole("button", {
					name: "Continue",
				}) as HTMLButtonElement
			).disabled,
		).toBe(true);
		fireEvent.keyDown(document, { key: "Backspace" });
		expect(field.value).toBe("CDFG-23");
		fireEvent.keyDown(document, { key: "4" });
		expect(get).not.toHaveBeenCalledWith("/auth/device/CDFG2346");
		// The last character sends the code, with no press of Continue.
		fireEvent.keyDown(document, { key: "6" });
		expect(await screen.findByText("Samsung TV")).toBeTruthy();
		expect(
			screen.getByText("Samsung Internet on Linux · 10.0.0.5"),
		).toBeTruthy();
		expect(get).toHaveBeenCalledWith("/auth/device/CDFG2346");
	});

	test("opens the device straight from the QR code link and approves it for a profile", async () => {
		params.value = new URLSearchParams("code=cdfg-2346");
		serve();
		post.mockResolvedValue({
			data: {
				status: "approved",
				deviceName: "Samsung TV",
				profileId: 2,
			},
		});
		renderWithClient(<LinkPage />);
		expect(await screen.findByText("Samsung TV")).toBeTruthy();

		const chooser = screen.getByLabelText("Profile for the TV");
		await waitFor(() =>
			expect(chooser.textContent).toContain("Ask on the TV"),
		);
		fireEvent.click(chooser);
		fireEvent.click(await screen.findByRole("option", { name: /Kid/ }));
		fireEvent.click(screen.getByText("Sign in the TV"));

		expect(await screen.findByText("Samsung TV is signed in")).toBeTruthy();
		expect(post).toHaveBeenCalledWith("/auth/device/CDFG2346/approve", {
			profileId: 2,
			pin: undefined,
		});
		expect(screen.getByText(/It watches as Kid/)).toBeTruthy();

		fireEvent.click(screen.getByText("Sign in another device"));
		expect(
			(screen.getByLabelText("Code shown on the TV") as HTMLInputElement)
				.value,
		).toBe("");
	});

	test("asks for the PIN of a protected profile", async () => {
		params.value = new URLSearchParams("code=CDFG2346");
		serve();
		post.mockResolvedValue({
			data: {
				status: "approved",
				deviceName: "Samsung TV",
				profileId: 3,
			},
		});
		renderWithClient(<LinkPage />);
		const chooser = await screen.findByLabelText("Profile for the TV");
		fireEvent.click(chooser);
		fireEvent.click(await screen.findByRole("option", { name: /Locked/ }));
		fireEvent.click(screen.getByText("Sign in the TV"));

		expect(await screen.findByText("PIN for Locked")).toBeTruthy();
		for (const digit of ["1", "2", "3", "4"]) {
			fireEvent.click(screen.getByRole("button", { name: digit }));
		}
		fireEvent.click(screen.getByRole("button", { name: "Enter PIN" }));
		await waitFor(() =>
			expect(post).toHaveBeenCalledWith("/auth/device/CDFG2346/approve", {
				profileId: 3,
				pin: "1234",
			}),
		);
	});

	test("denies the device", async () => {
		params.value = new URLSearchParams("code=CDFG2346");
		serve();
		post.mockResolvedValue({
			data: {
				status: "denied",
				deviceName: "Samsung TV",
				profileId: null,
			},
		});
		renderWithClient(<LinkPage />);
		fireEvent.click(await screen.findByText("Deny"));
		expect(
			await screen.findByText("Samsung TV was not signed in"),
		).toBeTruthy();
		expect(post).toHaveBeenCalledWith("/auth/device/CDFG2346/deny");
	});

	test("shows why a kids profile can not approve and offers only deny", async () => {
		params.value = new URLSearchParams("code=CDFG2346");
		serve(
			linkInfo({
				approvalBlockedReason:
					"A kids profile can't sign in other devices. Switch to another profile on this phone first.",
			}),
		);
		renderWithClient(<LinkPage />);
		expect(
			await screen.findByText(
				/A kids profile can't sign in other devices/,
			),
		).toBeTruthy();
		expect(screen.queryByText("Sign in the TV")).toBeNull();
		expect(screen.queryByLabelText("Profile for the TV")).toBeNull();
		expect(screen.getByText("Deny")).toBeTruthy();
	});

	test("a phone types the code with its own keyboard and gets no keypad", async () => {
		const matchMedia = window.matchMedia;
		window.matchMedia = ((query: string) => ({
			matches: query === "(pointer: coarse)",
			addEventListener: () => {},
			removeEventListener: () => {},
		})) as unknown as typeof window.matchMedia;
		try {
			serve();
			renderWithClient(<LinkPage />);
			const field = screen.getByLabelText(
				"Code shown on the TV",
			) as HTMLInputElement;
			await waitFor(() =>
				expect(screen.queryByRole("button", { name: "C" })).toBeNull(),
			);
			expect(
				screen.getByRole("button", { name: /Continue/ }),
			).toBeTruthy();

			fireEvent.change(field, { target: { value: "cdfg-2346" } });
			expect(await screen.findByText("Samsung TV")).toBeTruthy();
		} finally {
			window.matchMedia = matchMedia;
		}
	});

	test("a refused code stays in the field and is not sent again until it changes", async () => {
		serve();
		renderWithClient(<LinkPage />);
		const field = screen.getByLabelText(
			"Code shown on the TV",
		) as HTMLInputElement;
		fireEvent.change(field, { target: { value: "HJKM7899" } });
		expect(
			await screen.findByText(
				"That code is not valid or has expired. Check the code on the TV and try again.",
			),
		).toBeTruthy();
		const requests = get.mock.calls.filter(
			([url]) => url === "/auth/device/HJKM7899",
		).length;
		expect(
			(screen.getByLabelText("Code shown on the TV") as HTMLInputElement)
				.value,
		).toBe("HJKM-7899");
		await new Promise((resolve) => setTimeout(resolve, 50));
		expect(
			get.mock.calls.filter(([url]) => url === "/auth/device/HJKM7899")
				.length,
		).toBe(requests);
	});

	test("goes back to the keypad with the reason when the code is wrong", async () => {
		params.value = new URLSearchParams("code=HJKM7899");
		serve();
		renderWithClient(<LinkPage />);
		expect(
			await screen.findByText(
				"That code is not valid or has expired. Check the code on the TV and try again.",
			),
		).toBeTruthy();
		expect(screen.getByLabelText("Code shown on the TV")).toBeTruthy();
	});
});
