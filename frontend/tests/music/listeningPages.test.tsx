import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import MixPage from "@/app/music/mixes/[kind]/[key]/page";
import LikedPage from "@/app/music/liked/page";
import RecentlyPlayedPage from "@/app/music/recent/page";
import MusicFoldersPage from "@/app/music/folders/page";
import { MusicNav } from "@/components/music/MusicNav";
import { renderWithClient } from "../renderWithClient";
import { routeGets, trackCard } from "./musicFixtures";

vi.mock("@/lib/api", () => {
	const client = {
		get: vi.fn(),
		post: vi.fn(),
		put: vi.fn(),
		patch: vi.fn(),
		delete: vi.fn(),
	};
	return { default: client, api: client };
});
let params: Record<string, string> = {};
let pathname = "/music";
vi.mock("next/navigation", () => ({
	useParams: () => params,
	useRouter: () => ({ push: vi.fn() }),
	usePathname: () => pathname,
}));
const playQueue = vi.fn();
const toggle = vi.fn();
let current: { id: number } | null = null;
vi.mock("@/components/player/MusicPlayerContext", () => ({
	useMusicPlayer: () => ({ playQueue, toggle, current, playing: true }),
}));
const granted = new Set<string>();
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({
		hasPermission: (permission: string) => granted.has(permission),
	}),
}));

const client = vi.mocked(api);

beforeEach(() => {
	vi.clearAllMocks();
	params = {};
	pathname = "/music";
	current = null;
	window.history.replaceState(null, "", "/music/folders");
	granted.clear();
	for (const permission of ["music.play", "music.view"])
		granted.add(permission);
});

describe("mixes", () => {
	test("an automatic playlist plays its playable songs and shuffles", async () => {
		params = { kind: "auto", key: "decade-1990" };
		routeGets(client.get, {
			"/music/auto-playlists/decade-1990": {
				key: "decade-1990",
				name: "1990s",
				kind: "auto",
				tracks: [
					trackCard(1, { explicit: true }),
					trackCard(2, { hasFile: false }),
					trackCard(3, { playCount: 4, rating: 5, liked: true }),
				],
			},
		});
		renderWithClient(<MixPage />);
		const list = await screen.findByRole("list", { name: "1990s" });
		expect(within(list).getAllByRole("listitem")).toHaveLength(3);
		expect(within(list).getByText("E")).toBeTruthy();
		expect(within(list).getByText("4 plays")).toBeTruthy();
		expect(
			within(list).getByRole("button", { name: "Unlike Song 3" }),
		).toBeTruthy();
		expect(
			(
				within(list).getByRole("button", {
					name: "Play Song 2",
				}) as HTMLButtonElement
			).disabled,
		).toBe(true);

		fireEvent.click(screen.getByRole("button", { name: "Play" }));
		expect(
			playQueue.mock.calls[0][0].map((track: { id: number }) => track.id),
		).toEqual([1, 3]);
		fireEvent.click(screen.getByRole("button", { name: "Shuffle" }));
		expect(playQueue).toHaveBeenCalledTimes(2);
		expect(
			[
				...playQueue.mock.calls[1][0].map(
					(track: { id: number }) => track.id,
				),
			].sort(),
		).toEqual([1, 3]);
	});

	test("a mood mix reads the mood route", async () => {
		params = { kind: "mood", key: "calm" };
		routeGets(client.get, {
			"/music/moods/calm": {
				key: "calm",
				name: "Calm",
				kind: "mood",
				tracks: [],
			},
		});
		renderWithClient(<MixPage />);
		expect(
			await screen.findByText("No songs in this mix yet."),
		).toBeTruthy();
		expect(screen.getAllByText("Calm").length).toBeGreaterThan(0);
	});

	test("the playing song's row pauses it", async () => {
		params = { kind: "mood", key: "focus" };
		current = { id: 2 };
		routeGets(client.get, {
			"/music/moods/focus": {
				name: "Focus",
				kind: "mood",
				tracks: [trackCard(2)],
			},
		});
		renderWithClient(<MixPage />);
		fireEvent.click(
			await screen.findByRole("button", { name: "Pause Song 2" }),
		);
		expect(toggle).toHaveBeenCalled();
		expect(playQueue).not.toHaveBeenCalled();
	});
});

describe("liked and recently played", () => {
	test("liked lists albums and songs", async () => {
		routeGets(client.get, {
			"/music/liked/tracks": {
				tracks: [trackCard(5, { liked: true })],
				total: 1,
			},
			"/music/liked/albums": {
				albums: [
					{
						id: 9,
						title: "Record",
						artistName: "Band",
						coverUrl: null,
						coverXlUrl: null,
					},
				],
			},
		});
		renderWithClient(<LikedPage />);
		const albums = await screen.findByRole("region", {
			name: "Liked albums",
		});
		expect(within(albums).getByText("Record").getAttribute("href")).toBe(
			"/music/album/9",
		);
		const songs = await screen.findByRole("list", { name: "Liked" });
		expect(within(songs).getByText("Song 5")).toBeTruthy();
		expect(client.get).toHaveBeenCalledWith("/music/liked/tracks", {
			params: { page: 1, limit: 100 },
		});
	});

	test("recently played lists the last songs", async () => {
		routeGets(client.get, {
			"/music/recently-played": {
				tracks: [trackCard(8, { playCount: 1 })],
			},
		});
		renderWithClient(<RecentlyPlayedPage />);
		const list = await screen.findByRole("list", {
			name: "Recently played",
		});
		expect(within(list).getByText("1 play")).toBeTruthy();
		expect(client.get).toHaveBeenCalledWith("/music/recently-played", {
			params: { limit: 100 },
		});
	});

	test("the section links show by permission and mark the open page", () => {
		pathname = "/music/liked";
		const { unmount } = renderWithClient(<MusicNav />);
		const nav = screen.getByRole("navigation", { name: "Music sections" });
		expect(
			within(nav)
				.getByText("Liked")
				.closest("a")
				?.getAttribute("aria-current"),
		).toBe("page");
		expect(within(nav).getByText("Playlists and mixes")).toBeTruthy();
		unmount();
		granted.delete("music.play");
		renderWithClient(<MusicNav />);
		const viewOnly = screen.getByRole("navigation", {
			name: "Music sections",
		});
		expect(within(viewOnly).queryByText("Liked")).toBeNull();
		expect(within(viewOnly).getByText("Folders")).toBeTruthy();
	});
});

describe("folder view", () => {
	test("opens a root, a folder and goes back up, keeping the folder in the address", async () => {
		routeGets(client.get, {
			"/music/folders": {
				roots: [
					{ id: 1, name: "Music", path: "/music", trackCount: 120 },
				],
			},
			"/music/folders/browse": (_url: string, config?: unknown) => {
				const path = (config as { params: { path: string } }).params
					.path;
				return path === "/music"
					? {
							path: "/music",
							name: "Music",
							root: "/music",
							parent: null,
							folders: [
								{
									name: "Band",
									path: "/music/Band",
									trackCount: 12,
								},
							],
							tracks: [],
						}
					: {
							path: "/music/Band",
							name: "Band",
							root: "/music",
							parent: "/music",
							folders: [],
							tracks: [trackCard(1), trackCard(2)],
						};
			},
		});
		renderWithClient(<MusicFoldersPage />);
		const roots = await screen.findByRole("list", {
			name: "Music folders",
		});
		expect(within(roots).getByText("120 songs")).toBeTruthy();
		fireEvent.click(within(roots).getByText("Music"));
		expect(window.location.search).toBe("?path=%2Fmusic");

		const folders = await screen.findByRole("list", { name: "Folders" });
		fireEvent.click(within(folders).getByText("Band"));
		const songs = await screen.findByRole("list", {
			name: "Songs in Band",
		});
		expect(within(songs).getAllByRole("listitem")).toHaveLength(2);

		fireEvent.click(screen.getByRole("button", { name: "Play" }));
		expect(playQueue.mock.calls[0][0]).toHaveLength(2);

		fireEvent.click(screen.getByRole("button", { name: "Up one folder" }));
		await waitFor(() =>
			expect(window.location.search).toBe("?path=%2Fmusic"),
		);
		fireEvent.click(
			await screen.findByRole("button", { name: "All folders" }),
		);
		expect(window.location.search).toBe("");
		expect(
			await screen.findByRole("list", { name: "Music folders" }),
		).toBeTruthy();
	});
});
