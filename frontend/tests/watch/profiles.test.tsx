import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import { AxiosError, AxiosHeaders } from "axios";
import api from "@/lib/api";
import PinPad from "@/components/watch/PinPad";
import ProfilePicker from "@/components/watch/ProfilePicker";
import ProfileEditor from "@/components/watch/ProfileEditor";
import WatchShell from "@/components/watch/WatchShell";
import { normalizeProfile, sessionKeyFromToken } from "@/lib/api/watch";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => {
	const client = {
		get: vi.fn(),
		post: vi.fn(),
		patch: vi.fn(),
		delete: vi.fn(),
	};
	return { default: client, api: client };
});
const push = vi.fn();
vi.mock("next/navigation", () => ({
	useRouter: () => ({ push, replace: vi.fn(), back: vi.fn() }),
	usePathname: () => "/watch",
}));
vi.mock("@/components/player/MusicPlayerContext", () => ({
	useMusicPlayer: () => ({ playQueue: vi.fn(), current: null }),
	useMusicProgress: () => ({ position: 0, duration: 0 }),
}));

const get = vi.mocked(api.get);
const post = vi.mocked(api.post);
const patch = vi.mocked(api.patch);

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

const profiles = [
	profile({ id: 1, name: "Sam", active: true }),
	profile({ id: 2, name: "Robin", hasPin: true }),
	profile({ id: 3, name: "Kit", isKids: true, maxAge: 7 }),
];

function axiosFailure(status: number, headers: Record<string, string> = {}) {
	return new AxiosError("failed", "ERR", undefined, undefined, {
		status,
		statusText: "",
		data: {},
		headers,
		config: { headers: new AxiosHeaders() },
	});
}

beforeEach(() => {
	get.mockReset();
	post.mockReset();
	patch.mockReset();
	push.mockReset();
	localStorage.clear();
	get.mockImplementation(async (url: string) => {
		if (url === "/profiles") return { data: profiles };
		if (url === "/profiles/active") return { data: profiles[0] };
		if (url === "/watch/home") return { data: { rows: [] } };
		throw new Error(`unexpected ${url}`);
	});
	post.mockResolvedValue({ data: {} });
});

describe("PIN pad", () => {
	test("takes digits from the buttons and the keyboard and submits", () => {
		const onSubmit = vi.fn();
		render(<PinPad title="PIN" onSubmit={onSubmit} onCancel={() => {}} />);
		const enter = screen.getByRole("button", {
			name: "Enter PIN",
		}) as HTMLButtonElement;
		expect(enter.disabled).toBe(true);
		fireEvent.click(screen.getByRole("button", { name: "1" }));
		fireEvent.click(screen.getByRole("button", { name: "2" }));
		fireEvent.keyDown(document, { key: "3" });
		fireEvent.keyDown(document, { key: "9" });
		fireEvent.keyDown(document, { key: "Backspace" });
		fireEvent.keyDown(document, { key: "4" });
		const filled = screen
			.getAllByTestId("pin-dot")
			.filter((dot) => dot.getAttribute("data-filled") === "true");
		expect(filled).toHaveLength(4);
		fireEvent.click(enter);
		expect(onSubmit).toHaveBeenCalledWith("1234");
	});

	test("stops at the longest PIN length", () => {
		const onSubmit = vi.fn();
		render(<PinPad title="PIN" onSubmit={onSubmit} onCancel={() => {}} />);
		for (const digit of "1234567890")
			fireEvent.keyDown(document, { key: digit });
		fireEvent.click(screen.getByRole("button", { name: "Enter PIN" }));
		expect(onSubmit).toHaveBeenCalledWith("12345678");
	});

	test("Escape cancels", () => {
		const onCancel = vi.fn();
		render(<PinPad title="PIN" onSubmit={() => {}} onCancel={onCancel} />);
		fireEvent.keyDown(document, { key: "Escape" });
		expect(onCancel).toHaveBeenCalled();
	});
});

describe("Profile picker", () => {
	test("selects a profile without a PIN at once", async () => {
		const onChosen = vi.fn();
		renderWithClient(<ProfilePicker onChosen={onChosen} />);
		fireEvent.click(await screen.findByRole("button", { name: /^Sam/ }));
		await waitFor(() =>
			expect(post).toHaveBeenCalledWith("/profiles/1/select", {}),
		);
		await waitFor(() => expect(onChosen).toHaveBeenCalled());
	});

	test("asks for the PIN of a protected profile and reports a wrong one", async () => {
		post.mockRejectedValueOnce(axiosFailure(403));
		const onChosen = vi.fn();
		renderWithClient(<ProfilePicker onChosen={onChosen} />);
		fireEvent.click(
			await screen.findByRole("button", { name: /Robin, PIN protected/ }),
		);
		expect(
			await screen.findByRole("dialog", { name: "PIN for Robin" }),
		).toBeTruthy();
		for (const digit of "0000") fireEvent.keyDown(document, { key: digit });
		fireEvent.click(screen.getByRole("button", { name: "Enter PIN" }));
		expect(await screen.findByText("That PIN is wrong.")).toBeTruthy();
		expect(onChosen).not.toHaveBeenCalled();

		for (const digit of "4321") fireEvent.keyDown(document, { key: digit });
		fireEvent.click(screen.getByRole("button", { name: "Enter PIN" }));
		await waitFor(() =>
			expect(post).toHaveBeenLastCalledWith("/profiles/2/select", {
				pin: "4321",
			}),
		);
		await waitFor(() => expect(onChosen).toHaveBeenCalled());
	});

	test("shows the wait time after too many tries", async () => {
		post.mockRejectedValueOnce(axiosFailure(429, { "retry-after": "120" }));
		renderWithClient(<ProfilePicker onChosen={() => {}} />);
		fireEvent.click(await screen.findByRole("button", { name: /Robin/ }));
		for (const digit of "1111") fireEvent.keyDown(document, { key: digit });
		fireEvent.click(screen.getByRole("button", { name: "Enter PIN" }));
		expect(
			await screen.findByText(
				"Too many tries. Wait 2 minutes and try again.",
			),
		).toBeTruthy();
	});

	test("marks kids profiles", async () => {
		renderWithClient(<ProfilePicker onChosen={() => {}} />);
		expect(
			await screen.findByRole("button", { name: /Kit, kids profile/ }),
		).toBeTruthy();
	});
});

describe("Watch shell profile gate", () => {
	test("asks who is watching when the session has not chosen a profile", async () => {
		renderWithClient(
			<WatchShell>
				<p>Home content</p>
			</WatchShell>,
		);
		expect(await screen.findByText("Who is watching?")).toBeTruthy();
		expect(screen.queryByText("Home content")).toBeNull();
		fireEvent.click(screen.getByRole("button", { name: /^Sam/ }));
		expect(await screen.findByText("Home content")).toBeTruthy();
	});

	test("goes straight in when the server says the session chose a profile", async () => {
		get.mockImplementation(async (url: string) => {
			if (url === "/profiles") return { data: profiles };
			return { data: { ...profiles[0], chosen: true } };
		});
		renderWithClient(
			<WatchShell>
				<p>Home content</p>
			</WatchShell>,
		);
		expect(await screen.findByText("Home content")).toBeTruthy();
	});

	test("goes straight in with a single profile", async () => {
		get.mockImplementation(async (url: string) => {
			if (url === "/profiles") return { data: [profiles[0]] };
			return { data: profiles[0] };
		});
		renderWithClient(
			<WatchShell>
				<p>Home content</p>
			</WatchShell>,
		);
		expect(await screen.findByText("Home content")).toBeTruthy();
	});
});

describe("Profile editor", () => {
	test("creates a kids profile with limits and a PIN", async () => {
		post.mockResolvedValue({ data: profile({ id: 9, name: "Ivy" }) });
		const onDone = vi.fn();
		renderWithClient(
			<ProfileEditor profile={null} canDelete={false} onDone={onDone} />,
		);
		fireEvent.change(screen.getByLabelText("Name"), {
			target: { value: "Ivy" },
		});
		fireEvent.click(screen.getByRole("radio", { name: "rocket" }));
		fireEvent.click(screen.getByRole("switch", { name: "Kids profile" }));
		fireEvent.click(screen.getByRole("button", { name: "Set a PIN" }));
		fireEvent.change(screen.getByLabelText("New PIN"), {
			target: { value: "12a34" },
		});
		fireEvent.click(screen.getByRole("button", { name: "Create profile" }));
		await waitFor(() =>
			expect(post).toHaveBeenCalledWith(
				"/profiles",
				expect.objectContaining({
					name: "Ivy",
					avatar: "rocket",
					isKids: true,
					maxAge: 12,
					dailyMinutes: null,
					pin: "1234",
				}),
			),
		);
		await waitFor(() => expect(onDone).toHaveBeenCalled());
	});

	test("removing a PIN needs the current PIN", async () => {
		patch.mockResolvedValue({ data: profiles[1] });
		renderWithClient(
			<ProfileEditor
				profile={normalizeProfile(profiles[1])}
				canDelete
				onDone={() => {}}
			/>,
		);
		fireEvent.click(screen.getByRole("button", { name: "Remove PIN" }));
		fireEvent.click(screen.getByRole("button", { name: "Save" }));
		expect(
			await screen.findByText("Enter the current PIN to change it."),
		).toBeTruthy();
		expect(patch).not.toHaveBeenCalled();
		fireEvent.change(screen.getByLabelText("Current PIN"), {
			target: { value: "5555" },
		});
		fireEvent.click(screen.getByRole("button", { name: "Save" }));
		await waitFor(() =>
			expect(patch).toHaveBeenCalledWith(
				"/profiles/2",
				expect.objectContaining({ pin: null, currentPin: "5555" }),
			),
		);
	});

	test("saves the skip settings and the still watching count beside autoplay", async () => {
		patch.mockResolvedValue({ data: profiles[0] });
		renderWithClient(
			<ProfileEditor
				profile={normalizeProfile(profiles[0])}
				canDelete
				onDone={() => {}}
			/>,
		);
		expect(
			screen
				.getByRole("switch", {
					name: "Play the next episode automatically",
				})
				.getAttribute("aria-checked"),
		).toBe("true");
		const intro = screen.getByRole("switch", {
			name: "Skip intros automatically",
		});
		expect(intro.getAttribute("aria-checked")).toBe("false");
		fireEvent.click(intro);
		fireEvent.click(
			screen.getByRole("switch", { name: "Skip credits automatically" }),
		);
		fireEvent.click(
			screen.getByRole("button", {
				name: "Ask if anyone is still watching",
			}),
		);
		fireEvent.click(
			screen.getByRole("option", { name: "After 5 episodes in a row" }),
		);
		fireEvent.click(screen.getByRole("button", { name: "Save" }));
		await waitFor(() =>
			expect(patch).toHaveBeenCalledWith(
				"/profiles/1",
				expect.objectContaining({
					autoplayNext: true,
					autoSkipIntro: true,
					autoSkipCredits: true,
					stillWatchingAfter: 5,
				}),
			),
		);
	});

	test("deletes a profile after confirmation", async () => {
		const remove = vi.mocked(api.delete);
		remove.mockResolvedValue({ data: undefined });
		renderWithClient(
			<ProfileEditor
				profile={normalizeProfile(profiles[2])}
				canDelete
				onDone={() => {}}
			/>,
		);
		fireEvent.click(screen.getByRole("button", { name: /Delete profile/ }));
		fireEvent.click(screen.getByRole("button", { name: "Delete" }));
		await waitFor(() => expect(remove).toHaveBeenCalledWith("/profiles/3"));
	});
});

describe("Profile helpers", () => {
	test("reads snake case fields and shortens times", () => {
		const read = normalizeProfile({
			id: 4,
			name: "Lu",
			is_kids: true,
			max_age: 9,
			bedtime_start: "20:30:00",
			start_in_watch_mode: true,
			has_pin: true,
			auto_skip_intro: true,
			still_watching_after: 0,
		});
		expect(read).toMatchObject({
			autoSkipIntro: true,
			autoSkipCredits: false,
			stillWatchingAfter: 0,
			isKids: true,
			maxAge: 9,
			bedtimeStart: "20:30",
			startInWatchMode: true,
			hasPin: true,
			autoplayNext: true,
		});
	});

	test("keys the profile choice by the session id in the token", () => {
		const payload = btoa(JSON.stringify({ sub: "5", sid: "abc" }));
		expect(sessionKeyFromToken(`access_token=x.${payload}.y`)).toBe(
			"sid-abc",
		);
		expect(sessionKeyFromToken("")).toBe("none");
	});
});
