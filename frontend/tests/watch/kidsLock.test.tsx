import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import KidsProfileLock, {
	isKidsAllowedPath,
} from "@/components/watch/KidsProfileLock";
import StartInWatchModeRedirect from "@/components/watch/StartInWatchModeRedirect";
import WatchTopBar from "@/components/watch/WatchTopBar";
import { normalizeProfile } from "@/lib/api/watch";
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
const replace = vi.fn();
const push = vi.fn();
vi.mock("next/navigation", () => ({
	useRouter: () => ({ push, replace, back: vi.fn() }),
	usePathname: () => "/movies",
}));

const get = vi.mocked(api.get);

function activeProfile(overrides: Record<string, unknown>) {
	get.mockImplementation(async (url: string) => {
		if (url === "/profiles/active")
			return {
				data: {
					id: 3,
					name: "Kit",
					avatar: "cat",
					color: "#22c55e",
					...overrides,
				},
			};
		throw new Error(`unexpected ${url}`);
	});
}

beforeEach(() => {
	get.mockReset();
	replace.mockReset();
	push.mockReset();
	sessionStorage.clear();
});

describe("kids profile lock", () => {
	test("sends a kids profile from a manage page to Watch mode", async () => {
		activeProfile({ isKids: true });
		renderWithClient(<KidsProfileLock pathname="/movies/4" />);
		await waitFor(() => expect(replace).toHaveBeenCalledWith("/watch"));
		expect(screen.getByTestId("kids-lock-cover")).toBeTruthy();
	});

	test("leaves Watch mode and the player alone", async () => {
		activeProfile({ isKids: true });
		renderWithClient(<KidsProfileLock pathname="/play/movie/4" />);
		await waitFor(() => expect(get).toHaveBeenCalled());
		expect(replace).not.toHaveBeenCalled();
	});

	test("does nothing for other profiles", async () => {
		activeProfile({ isKids: false });
		renderWithClient(<KidsProfileLock pathname="/settings" />);
		await waitFor(() => expect(get).toHaveBeenCalled());
		expect(replace).not.toHaveBeenCalled();
		expect(screen.queryByTestId("kids-lock-cover")).toBeNull();
	});

	test("allowed paths", () => {
		expect(isKidsAllowedPath("/watch")).toBe(true);
		expect(isKidsAllowedPath("/watch/movie/1")).toBe(true);
		expect(isKidsAllowedPath("/play/episode/2")).toBe(true);
		expect(isKidsAllowedPath("/offline")).toBe(true);
		expect(isKidsAllowedPath("/watchlist")).toBe(false);
		expect(isKidsAllowedPath("/")).toBe(false);
	});

	test("the profile menu hides Manage for a kids profile", () => {
		renderWithClient(
			<WatchTopBar
				pathname="/watch"
				profile={normalizeProfile({ id: 3, name: "Kit", isKids: true })}
			/>,
		);
		fireEvent.click(screen.getByRole("button", { name: "Profile Kit" }));
		expect(
			screen.getByRole("button", { name: /Switch profile/ }),
		).toBeTruthy();
		expect(
			screen.queryByRole("button", { name: /Back to Manage/ }),
		).toBeNull();
		expect(
			screen.queryByRole("button", { name: /Manage profiles/ }),
		).toBeNull();
	});

	test("the profile menu offers Manage for other profiles", () => {
		renderWithClient(
			<WatchTopBar
				pathname="/watch"
				profile={normalizeProfile({ id: 1, name: "Sam" })}
			/>,
		);
		fireEvent.click(screen.getByRole("button", { name: "Profile Sam" }));
		fireEvent.click(screen.getByRole("button", { name: /Back to Manage/ }));
		expect(push).toHaveBeenCalledWith("/");
		expect(sessionStorage.getItem("kinora.watch.startRedirectDone")).toBe(
			"1",
		);
	});
});

describe("start in Watch mode", () => {
	test("sends the first dashboard visit to Watch mode", async () => {
		activeProfile({ isKids: false, startInWatchMode: true });
		renderWithClient(<StartInWatchModeRedirect />);
		await waitFor(() => expect(replace).toHaveBeenCalledWith("/watch"));
	});

	test("stays on the dashboard after Back to Manage", async () => {
		sessionStorage.setItem("kinora.watch.startRedirectDone", "1");
		activeProfile({ isKids: false, startInWatchMode: true });
		renderWithClient(<StartInWatchModeRedirect />);
		await waitFor(() => expect(get).toHaveBeenCalled());
		expect(replace).not.toHaveBeenCalled();
	});

	test("stays on the dashboard when the preference is off", async () => {
		activeProfile({ isKids: false, startInWatchMode: false });
		renderWithClient(<StartInWatchModeRedirect />);
		await waitFor(() => expect(get).toHaveBeenCalled());
		expect(replace).not.toHaveBeenCalled();
	});
});
