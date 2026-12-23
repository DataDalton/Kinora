import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import QuickSearch, { QuickSearchDialog } from "@/components/QuickSearch";
import Navigation from "@/components/Navigation";
import { renderWithClient } from "../renderWithClient";

const push = vi.hoisted(() => vi.fn());
const sidebar = vi.hoisted(() => ({ collapsed: false }));

vi.mock("@/lib/api", () => {
	const client = { get: vi.fn(), post: vi.fn() };
	return { default: client, api: client };
});
vi.mock("next/navigation", () => ({
	useRouter: () => ({ push }),
	usePathname: () => "/",
}));
vi.mock("next/image", () => ({
	default: ({ src }: { src: string }) => <img alt="" src={src} />,
}));
vi.mock("@/contexts/SidebarContext", () => ({
	useSidebar: () => ({
		collapsed: sidebar.collapsed,
		toggleCollapsed: vi.fn(),
	}),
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

const TYPES = ["movie", "show", "anime", "album", "artist"].map((key) => ({
	key,
	label: key,
	path: `/${key}-page/{id}`,
}));
const MATCHES = [
	{
		id: 4,
		title: "Harbor",
		media_type: "movie",
		poster_path: "/harbor.jpg",
		detail: "1991",
	},
	{
		id: 7,
		title: "Harbor Songs",
		media_type: "album",
		poster_path: "https://covers.example/harbor.jpg",
		detail: "The Boats",
	},
	{
		id: 9,
		title: "Harbor Lights",
		media_type: "show",
		poster_path: null,
		detail: null,
	},
];

beforeEach(() => {
	push.mockClear();
	sidebar.collapsed = false;
	document.cookie = "access_token=test-token; path=/";
	get.mockReset();
	get.mockImplementation(async (url: string) => {
		if (url === "/library-search") return { data: MATCHES };
		if (url === "/media-types/")
			return { data: { scopes: [], media_types: TYPES } };
		return { data: {} };
	});
});

async function searchFor(text: string) {
	const box = screen.getByRole("combobox", { name: "Search your library" });
	fireEvent.focus(box);
	fireEvent.change(box, { target: { value: text } });
	await screen.findByRole("option", { name: /Harbor Songs/ });
	return box;
}

describe("quick search results", () => {
	test("each result opens the item itself and shows its own picture", async () => {
		renderWithClient(<QuickSearch />);
		await searchFor("harbor");
		const [movie, album, show] = screen.getAllByRole("option");
		expect(movie.getAttribute("href")).toBe("/movie-page/4");
		expect(album.getAttribute("href")).toBe("/album-page/7");
		expect(show.getAttribute("href")).toBe("/show-page/9");
		expect(movie.querySelector("img")?.getAttribute("src")).toBe(
			"https://image.tmdb.org/t/p/w92/harbor.jpg",
		);
		expect(album.querySelector("img")?.getAttribute("src")).toBe(
			"https://covers.example/harbor.jpg",
		);
		// Without a poster the type's icon stands in.
		expect(show.querySelector("img")).toBeNull();
		expect(show.querySelector("svg")).toBeTruthy();
	});

	test("the arrow keys move through the results and Enter opens one", async () => {
		renderWithClient(<QuickSearch />);
		const box = await searchFor("harbor");
		const chosen = () =>
			screen
				.getAllByRole("option")
				.findIndex(
					(option) => option.getAttribute("aria-selected") === "true",
				);
		expect(chosen()).toBe(0);
		fireEvent.keyDown(box, { key: "ArrowDown" });
		expect(chosen()).toBe(1);
		expect(box.getAttribute("aria-activedescendant")).toBe(
			screen.getAllByRole("option")[1].id,
		);
		fireEvent.keyDown(box, { key: "ArrowUp" });
		fireEvent.keyDown(box, { key: "ArrowUp" });
		// Going up from the first result reaches the entry that adds new media.
		expect(chosen()).toBe(3);
		fireEvent.keyDown(box, { key: "ArrowDown" });
		fireEvent.keyDown(box, { key: "ArrowDown" });
		fireEvent.keyDown(box, { key: "Enter" });
		expect(push).toHaveBeenCalledWith("/album-page/7");
	});

	test("Enter pressed before the answer opens the best match", async () => {
		renderWithClient(<QuickSearch />);
		const box = screen.getByRole("combobox");
		fireEvent.focus(box);
		fireEvent.change(box, { target: { value: "harbor" } });
		fireEvent.keyDown(box, { key: "Enter" });
		await waitFor(() => expect(push).toHaveBeenCalledWith("/movie-page/4"));
	});

	test("Escape closes the results and keeps the text", async () => {
		renderWithClient(<QuickSearch />);
		const box = await searchFor("harbor");
		fireEvent.keyDown(box, { key: "Escape" });
		expect(screen.queryByRole("listbox")).toBeNull();
		expect((box as HTMLInputElement).value).toBe("harbor");
	});

	test("a search that fails says so", async () => {
		get.mockImplementation(async (url: string) => {
			if (url === "/media-types/")
				return { data: { scopes: [], media_types: TYPES } };
			throw { response: { data: { detail: "The database is busy" } } };
		});
		renderWithClient(<QuickSearch />);
		const box = screen.getByRole("combobox");
		fireEvent.focus(box);
		fireEvent.change(box, { target: { value: "harbor" } });
		expect(await screen.findByText("The database is busy")).toBeTruthy();
	});
});

describe("quick search dialog", () => {
	test("takes the focus and closes on Escape and on opening a result", async () => {
		const onClose = vi.fn();
		renderWithClient(<QuickSearchDialog onClose={onClose} />);
		const box = screen.getByRole("combobox");
		expect(document.activeElement).toBe(box);
		fireEvent.keyDown(box, { key: "Escape" });
		expect(onClose).toHaveBeenCalledTimes(1);
		await searchFor("harbor");
		fireEvent.keyDown(box, { key: "Enter" });
		expect(push).toHaveBeenCalledWith("/movie-page/4");
		expect(onClose).toHaveBeenCalledTimes(2);
	});

	test.each([true, false])(
		"opens from a button, with the sidebar collapsed: %s",
		async (collapsed) => {
			sidebar.collapsed = collapsed;
			renderWithClient(<Navigation />);
			// The phone header always has one, the collapsed sidebar adds its own.
			const buttons = await screen.findAllByRole("button", {
				name: /search/i,
			});
			expect(buttons).toHaveLength(collapsed ? 2 : 1);
			fireEvent.click(buttons[0]);
			const dialog = await screen.findByRole("dialog", {
				name: "Search your library",
			});
			expect(within(dialog).getByRole("combobox")).toBeTruthy();
		},
	);
});
