import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import HomePage from "@/app/page";
import { renderWithClient } from "../renderWithClient";

const access = vi.hoisted(() => ({ hidden: new Set<string>(), isAdmin: true }));

vi.mock("@/lib/api", () => {
	const client = { get: vi.fn(), post: vi.fn() };
	return { default: client, api: client };
});
vi.mock("next/image", () => ({
	default: ({ alt }: { alt: string }) => <span>{alt}</span>,
}));
vi.mock("@/components/watch/StartInWatchModeRedirect", () => ({
	default: () => null,
}));
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({
		canView: (type: string) => !access.hidden.has(type),
		isAdmin: access.isAdmin,
		loading: false,
	}),
}));

const get = vi.mocked(api.get);
const post = vi.mocked(api.post);

const DONE = {
	is_setup_complete: true,
	has_download_client: true,
	has_tmdb_key: true,
	has_root_folders: true,
	is_admin: true,
	is_finished: true,
};
let setup = DONE;
const TOTALS: Record<string, number> = {
	"/movies": 1200,
	"/shows": 34,
	"/anime": 5,
	"/music/artists": 6,
};
let failing: Set<string>;
let rows: Record<string, object[]>;

const card = (label: string) => screen.getByText(label).closest("a")!;

beforeEach(() => {
	access.hidden.clear();
	access.isAdmin = true;
	setup = DONE;
	failing = new Set();
	rows = {
		"/movies": [{ id: 1, title: "Oldest", created_at: "2026-01-01" }],
		"/shows": [{ id: 2, title: "Newest", created_at: "2026-03-01" }],
		"/anime": [{ id: 3, title: "Middle", created_at: "2026-02-01" }],
		"/music/albums": [],
	};
	post.mockReset();
	post.mockResolvedValue({ data: {} });
	get.mockReset();
	get.mockImplementation(async (url: string) => {
		if (url === "/setup/status") return { data: setup };
		if (url === "/media-types/")
			return { data: { scopes: [], media_types: [] } };
		if (failing.has(url)) throw new Error("no answer");
		const field = url.split("/").at(-1)!;
		return { data: { total: TOTALS[url] ?? 0, [field]: rows[url] ?? [] } };
	});
});

describe("dashboard libraries", () => {
	test("one library that fails leaves the other counts showing", async () => {
		failing.add("/shows");
		renderWithClient(<HomePage />);
		await screen.findByText("1,200");
		await waitFor(() =>
			expect(card("TV Shows").textContent).toContain("Couldn't load"),
		);
		expect(card("Anime").textContent).toContain("5");
		expect(card("Music").textContent).toContain("6");
		// The titles of the libraries that answered still show.
		expect(await screen.findAllByText("Oldest")).toBeTruthy();
	});

	test("a library without permission is neither shown nor asked for", async () => {
		access.hidden.add("music");
		renderWithClient(<HomePage />);
		await screen.findByText("1,200");
		expect(screen.queryByText("Music")).toBeNull();
		const asked = get.mock.calls.map(([url]) => url);
		expect(asked.filter((url) => url.startsWith("/music"))).toEqual([]);
	});

	test("recently added is ordered by date across libraries", async () => {
		renderWithClient(<HomePage />);
		await screen.findAllByText("Newest");
		const titles = [...document.querySelectorAll("p.truncate")].map(
			(title) => title.textContent,
		);
		expect(titles).toEqual(["Newest", "Middle", "Oldest"]);
		const sorts = get.mock.calls
			.filter(([, config]) => (config as any)?.params?.page === 1)
			.map(([url, config]) => [url, (config as any).params.sort]);
		expect(sorts).toContainEqual(["/shows", "added"]);
		expect(sorts).toContainEqual(["/anime", "added"]);
	});

	test("a failed load offers a retry and is not called an empty library", async () => {
		for (const path of ["/movies", "/shows", "/anime", "/music/albums"])
			failing.add(path);
		renderWithClient(<HomePage />);
		expect(
			await screen.findByText("Couldn't load recently added titles"),
		).toBeTruthy();
		expect(screen.queryByText("Welcome to Kinora!")).toBeNull();
		failing.clear();
		fireEvent.click(screen.getByText("Retry"));
		expect(await screen.findAllByText("Newest")).toBeTruthy();
	});

	test("an empty library offers ways to add something", async () => {
		rows = {};
		renderWithClient(<HomePage />);
		expect(await screen.findByText("Welcome to Kinora!")).toBeTruthy();
		expect(screen.getByText("Add Media")).toBeTruthy();
	});
});

describe("finish setup card", () => {
	test("lists what is missing and links to where it is set", async () => {
		setup = {
			...DONE,
			is_setup_complete: false,
			has_tmdb_key: false,
			is_finished: false,
		};
		renderWithClient(<HomePage />);
		expect(await screen.findByText("Finish setup")).toBeTruthy();
		expect(
			screen
				.getByText("Add a TMDB key")
				.closest("a")
				?.getAttribute("href"),
		).toBe("/settings?section=api-keys");
		expect(
			screen.getByText("Connect a download client").closest("a"),
		).toBeNull();
		expect(screen.queryByText("Finish Setup")).toBeNull();
	});

	test("finishes once everything is in place", async () => {
		setup = { ...DONE, is_finished: false };
		renderWithClient(<HomePage />);
		fireEvent.click(await screen.findByText("Finish Setup"));
		await waitFor(() =>
			expect(post).toHaveBeenCalledWith("/setup/complete"),
		);
		setup = DONE;
	});

	test("is gone once finished and never shows to other users", async () => {
		renderWithClient(<HomePage />);
		await screen.findByText("1,200");
		expect(screen.queryByText("Finish setup")).toBeNull();
		access.isAdmin = false;
		setup = { ...DONE, is_finished: false };
		get.mockClear();
		renderWithClient(<HomePage />);
		await screen.findAllByText("1,200");
		expect(get.mock.calls.map(([url]) => url)).not.toContain(
			"/setup/status",
		);
	});
});
