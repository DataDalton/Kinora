import {
	act,
	fireEvent,
	screen,
	waitFor,
	within,
} from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import PlaylistsPage from "@/app/music/playlists/page";
import PlaylistPage from "@/app/music/playlists/[id]/page";
import { playlistNameFromFile } from "@/components/music/PlaylistImportDialog";
import { renderWithClient } from "../renderWithClient";
import { playlistSummary, routeGets, trackCard } from "./musicFixtures";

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
const push = vi.fn();
let routeId = "1";
vi.mock("next/navigation", () => ({
	useParams: () => ({ id: routeId }),
	useRouter: () => ({ push }),
	usePathname: () => "/music/playlists",
}));
const playQueue = vi.fn();
vi.mock("@/components/player/MusicPlayerContext", () => ({
	useMusicPlayer: () => ({ playQueue, current: null, playing: false }),
}));
const granted = new Set<string>();
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({
		hasPermission: (permission: string) => granted.has(permission),
		user: { id: 1 },
	}),
}));
let isKids = false;
vi.mock("@/components/watch/useViewerProfiles", () => ({
	useActiveProfile: () => ({ data: { isKids } }),
}));

const client = vi.mocked(api);

const ROAD_TRIP = {
	...playlistSummary(1, { name: "Road trip", trackCount: 3 }),
	tracks: [1, 2, 3].map((id, position) => ({
		entryId: 100 + id,
		position,
		addedAt: null,
		addedBy: "ana",
		track: trackCard(id),
	})),
};

beforeEach(() => {
	vi.clearAllMocks();
	routeId = "1";
	isKids = false;
	granted.clear();
	for (const permission of ["music.play", "music.view"])
		granted.add(permission);
	routeGets(client.get, {
		"/music/playlists": {
			own: [playlistSummary(1, { name: "Road trip" })],
			shared: [
				playlistSummary(3, {
					name: "Team mix",
					isOwner: false,
					owner: { userId: 2, username: "ben", profileName: "Ben" },
					visibility: "collaborative",
				}),
			],
		},
		"/music/auto-playlists": {
			playlists: [
				{
					key: "onRepeat",
					name: "On Repeat",
					kind: "auto",
					group: "auto",
					trackCount: 25,
					coverUrls: [],
				},
				{
					key: "decade-1990",
					name: "1990s",
					kind: "auto",
					group: "mix",
					trackCount: 40,
					coverUrls: [],
				},
			],
			moods: [
				{ key: "calm", name: "Calm", kind: "mood", trackCount: 18 },
			],
		},
		"/music/playlists/1": ROAD_TRIP,
		"/music/genres": { genres: [{ name: "Jazz", count: 3 }] },
	});
});

describe("playlists page", () => {
	test("lists own and shared playlists, automatic playlists, decade mixes and moods", async () => {
		renderWithClient(<PlaylistsPage />);
		const own = await screen.findByRole("region", {
			name: "Your playlists",
		});
		expect(within(own).getByText("Road trip")).toBeTruthy();
		const shared = screen.getByRole("region", { name: "Shared with you" });
		expect(within(shared).getByText("Team mix")).toBeTruthy();
		expect(within(shared).getByText(/Ben/)).toBeTruthy();
		const madeForYou = await screen.findByRole("region", {
			name: "Made for you",
		});
		expect(
			within(madeForYou)
				.getByText("On Repeat")
				.closest("a")
				?.getAttribute("href"),
		).toBe("/music/mixes/auto/onRepeat");
		const decades = screen.getByRole("region", {
			name: "Decades and daily mixes",
		});
		expect(within(decades).getByText("1990s")).toBeTruthy();
		const moods = screen.getByRole("region", { name: "Moods" });
		expect(
			within(moods).getByText("Calm").closest("a")?.getAttribute("href"),
		).toBe("/music/mixes/mood/calm");
	});

	test("creates a shared playlist and opens it", async () => {
		client.post.mockResolvedValue({
			data: { ...playlistSummary(8, { name: "Friday" }), tracks: [] },
		});
		renderWithClient(<PlaylistsPage />);
		fireEvent.click(
			await screen.findByRole("button", { name: "New playlist" }),
		);
		const dialog = screen.getByRole("dialog", { name: "New playlist" });
		fireEvent.change(within(dialog).getByLabelText("Name"), {
			target: { value: "Friday" },
		});
		fireEvent.click(
			within(dialog).getByRole("button", { name: "Who can use it" }),
		);
		fireEvent.click(
			screen.getByRole("option", { name: /Others can listen and edit/ }),
		);
		expect(
			within(dialog).getByText("Everyone on this server"),
		).toBeTruthy();
		fireEvent.click(within(dialog).getByRole("button", { name: "Create" }));
		await waitFor(() =>
			expect(push).toHaveBeenCalledWith("/music/playlists/8"),
		);
		expect(client.post).toHaveBeenCalledWith("/music/playlists", {
			name: "Friday",
			description: null,
			kind: "manual",
			visibility: "collaborative",
			sharedWith: [],
		});
	});

	test("shares with named people from the user directory without any admin permission", async () => {
		routeGets(client.get, {
			"/music/playlists": { own: [], shared: [] },
			"/users/directory": {
				users: [
					{ id: 1, username: "me", displayName: "me" },
					{ id: 2, username: "ben", displayName: "ben" },
					{ id: 3, username: "cy", displayName: "cy" },
				],
			},
		});
		client.post.mockResolvedValue({
			data: { ...playlistSummary(9), tracks: [] },
		});
		renderWithClient(<PlaylistsPage />);
		fireEvent.click(
			await screen.findByRole("button", { name: "New playlist" }),
		);
		const dialog = screen.getByRole("dialog");
		fireEvent.change(within(dialog).getByLabelText("Name"), {
			target: { value: "For Ben" },
		});
		fireEvent.click(
			within(dialog).getByRole("button", { name: "Who can use it" }),
		);
		fireEvent.click(
			screen.getByRole("option", {
				name: /^Others can listen\b(?! and)/,
			}),
		);
		fireEvent.click(
			await within(dialog).findByRole("button", {
				name: "Share with a person",
			}),
		);
		expect(screen.queryByRole("option", { name: "me" })).toBeNull();
		fireEvent.click(screen.getByRole("option", { name: "ben" }));
		expect(
			within(dialog).getByRole("button", {
				name: "Stop sharing with ben",
			}),
		).toBeTruthy();
		fireEvent.click(within(dialog).getByRole("button", { name: "Create" }));
		await waitFor(() => expect(client.post).toHaveBeenCalled());
		expect(client.post.mock.calls[0][1]).toMatchObject({
			visibility: "shared",
			sharedWith: [2],
		});
	});

	test("the smart playlist editor previews the matching songs as rules change", async () => {
		client.post.mockImplementation(async (url: string, body: unknown) => {
			if (url === "/music/playlists/preview")
				return {
					data: {
						tracks: [trackCard(1, { title: "Blue in Green" })],
						total: 31,
						body,
					},
				};
			return {
				data: { ...playlistSummary(12, { kind: "smart" }), tracks: [] },
			};
		});
		renderWithClient(<PlaylistsPage />);
		fireEvent.click(
			await screen.findByRole("button", { name: "New smart playlist" }),
		);
		const dialog = screen.getByRole("dialog", { name: "New playlist" });
		expect(
			within(dialog).getByText("Add at least one value to Genre."),
		).toBeTruthy();
		fireEvent.change(within(dialog).getByLabelText("Genre to add"), {
			target: { value: "Jazz" },
		});
		fireEvent.keyDown(within(dialog).getByLabelText("Genre to add"), {
			key: "Enter",
		});
		expect(
			await within(dialog).findByText(
				"31 songs match right now",
				undefined,
				{
					timeout: 2000,
				},
			),
		).toBeTruthy();
		expect(within(dialog).getByText("Blue in Green")).toBeTruthy();
		expect(client.post).toHaveBeenCalledWith("/music/playlists/preview", {
			rules: {
				match: "all",
				conditions: [
					{ field: "genre", op: "includes", value: ["Jazz"] },
				],
			},
			sort: "random",
			limit: null,
		});

		fireEvent.change(within(dialog).getByLabelText("Name"), {
			target: { value: "Jazz now" },
		});
		fireEvent.change(within(dialog).getByPlaceholderText("No limit"), {
			target: { value: "50" },
		});
		fireEvent.click(within(dialog).getByRole("button", { name: "Create" }));
		await waitFor(() =>
			expect(client.post).toHaveBeenCalledWith(
				"/music/playlists",
				expect.objectContaining({
					name: "Jazz now",
					kind: "smart",
					rules: {
						match: "all",
						conditions: [
							{ field: "genre", op: "includes", value: ["Jazz"] },
						],
					},
					sort: "random",
					limit: 50,
				}),
			),
		);
	});

	test("a kids profile gets no explicit field in the rule builder", async () => {
		isKids = true;
		renderWithClient(<PlaylistsPage />);
		fireEvent.click(
			await screen.findByRole("button", { name: "New smart playlist" }),
		);
		fireEvent.click(
			screen.getByRole("button", { name: "Field of condition 1" }),
		);
		expect(screen.getByRole("option", { name: "Mood" })).toBeTruthy();
		expect(screen.queryByRole("option", { name: "Explicit" })).toBeNull();
	});

	test("imports an M3U file and lists the lines that matched nothing", async () => {
		client.post.mockResolvedValue({
			data: {
				playlist: {
					...playlistSummary(20, { name: "Old phone" }),
					tracks: [],
				},
				matched: 14,
				unmatched: [
					{
						line: 7,
						path: "/old/a.mp3",
						artist: "Nobody",
						title: "Lost",
					},
					{ line: 9, path: "C:\\b.flac", artist: null, title: null },
				],
			},
		});
		renderWithClient(<PlaylistsPage />);
		fireEvent.click(
			await screen.findByRole("button", { name: "Import M3U" }),
		);
		const dialog = screen.getByRole("dialog", {
			name: "Import a playlist",
		});
		const file = new File(["#EXTM3U\n/old/a.mp3\n"], "Old phone.m3u8", {
			type: "audio/x-mpegurl",
		});
		const input = dialog.querySelector(
			"input[type=file]",
		) as HTMLInputElement;
		await act(async () => {
			fireEvent.change(input, { target: { files: [file] } });
		});
		await waitFor(() =>
			expect(
				(within(dialog).getByLabelText("Name") as HTMLInputElement)
					.value,
			).toBe("Old phone"),
		);
		fireEvent.click(within(dialog).getByRole("button", { name: "Import" }));
		expect(
			await within(dialog).findByText(
				"14 songs matched. 2 lines found no song.",
			),
		).toBeTruthy();
		const lines = within(dialog).getByRole("list", {
			name: "Lines without a match",
		});
		expect(within(lines).getByText("Nobody - Lost")).toBeTruthy();
		expect(within(lines).getByText("C:\\b.flac")).toBeTruthy();
		expect(
			within(dialog).getByText("Open playlist").getAttribute("href"),
		).toBe("/music/playlists/20");
		expect(client.post).toHaveBeenCalledWith("/music/playlists/import", {
			name: "Old phone",
			content: "#EXTM3U\n/old/a.mp3\n",
			visibility: "private",
		});
	});

	test("playlist names come from the file name", () => {
		expect(playlistNameFromFile("C:\\music\\Summer.M3U")).toBe("Summer");
		expect(playlistNameFromFile("/a/b/Road trip.m3u8")).toBe("Road trip");
	});
});

// The server's copy of the playlist, changed by moves and removals.
function servePlaylist() {
	let entries = [...ROAD_TRIP.tracks];
	routeGets(client.get, {
		"/music/playlists/1": () => ({ ...ROAD_TRIP, tracks: entries }),
	});
	client.post.mockImplementation(async (url: string, body: unknown) => {
		if (url === "/music/playlists/1/move") {
			const { entryId, toIndex } = body as {
				entryId: number;
				toIndex: number;
			};
			const from = entries.findIndex(
				(entry) => entry.entryId === entryId,
			);
			const next = [...entries];
			const [moved] = next.splice(from, 1);
			next.splice(toIndex, 0, moved);
			entries = next;
		}
		return { data: null };
	});
	client.delete.mockImplementation(async (url: string) => {
		const id = Number(new URL(url, "http://x").searchParams.get("entryId"));
		entries = entries.filter((entry) => entry.entryId !== id);
		return { data: { removed: 1 } };
	});
}

describe("playlist page", () => {
	test("reorders with Alt and the arrow keys, the move buttons and drag and drop", async () => {
		servePlaylist();
		renderWithClient(<PlaylistPage />);
		const list = await screen.findByRole("list", {
			name: "Songs of Road trip",
		});
		const rows = () => within(list).getAllByRole("listitem");
		const order = () => rows().map((row) => row.getAttribute("aria-label"));
		expect(order()).toEqual(["Song 1", "Song 2", "Song 3"]);

		fireEvent.keyDown(rows()[0], { key: "ArrowDown", altKey: true });
		expect(client.post).toHaveBeenLastCalledWith(
			"/music/playlists/1/move",
			{
				entryId: 101,
				toIndex: 1,
			},
		);
		await waitFor(() =>
			expect(order()).toEqual(["Song 2", "Song 1", "Song 3"]),
		);

		fireEvent.click(
			within(list).getByRole("button", { name: "Move Song 3 up" }),
		);
		expect(client.post).toHaveBeenLastCalledWith(
			"/music/playlists/1/move",
			{
				entryId: 103,
				toIndex: 1,
			},
		);
		await waitFor(() =>
			expect(order()).toEqual(["Song 2", "Song 3", "Song 1"]),
		);

		// Plain arrow keys leave the order alone.
		const before = client.post.mock.calls.length;
		fireEvent.keyDown(rows()[0], { key: "ArrowDown" });
		expect(client.post.mock.calls.length).toBe(before);

		const dataTransfer = {
			data: {} as Record<string, string>,
			setData(type: string, value: string) {
				this.data[type] = value;
			},
			getData(type: string) {
				return this.data[type];
			},
			effectAllowed: "",
			dropEffect: "",
		};
		fireEvent.dragStart(rows()[0], { dataTransfer });
		fireEvent.dragOver(rows()[2], { dataTransfer });
		fireEvent.drop(rows()[2], { dataTransfer });
		expect(client.post).toHaveBeenLastCalledWith(
			"/music/playlists/1/move",
			{
				entryId: 102,
				toIndex: 2,
			},
		);
		await waitFor(() =>
			expect(order()).toEqual(["Song 3", "Song 1", "Song 2"]),
		);
	});

	test("removes a song, plays from a row and exports the file", async () => {
		servePlaylist();
		const blob = new Blob(["#EXTM3U"]);
		const createUrl = vi.fn(() => "blob:playlist");
		const revokeUrl = vi.fn();
		Object.assign(URL, {
			createObjectURL: createUrl,
			revokeObjectURL: revokeUrl,
		});
		const playlistAnswer = client.get.getMockImplementation()!;
		client.get.mockImplementation(async (url: string) =>
			url.startsWith("/music/playlists/1/export")
				? { data: blob }
				: playlistAnswer(url),
		);
		renderWithClient(<PlaylistPage />);
		const list = await screen.findByRole("list", {
			name: "Songs of Road trip",
		});

		fireEvent.click(
			within(list).getByRole("button", { name: "Play Song 2" }),
		);
		expect(playQueue).toHaveBeenCalled();
		expect(playQueue.mock.calls[0][1]).toBe(1);

		fireEvent.click(
			within(list).getByRole("button", { name: "Remove Song 2" }),
		);
		expect(client.delete).toHaveBeenCalledWith(
			"/music/playlists/1/tracks?entryId=102",
		);
		await waitFor(() =>
			expect(within(list).queryByText("Song 2")).toBeNull(),
		);

		fireEvent.click(screen.getByRole("button", { name: "Export M3U" }));
		await waitFor(() => expect(createUrl).toHaveBeenCalledWith(blob));
		expect(client.get).toHaveBeenCalledWith(
			"/music/playlists/1/export?pathStyle=relative",
			{ responseType: "blob" },
		);
	});

	test("a playlist shared for listening has no editing controls", async () => {
		routeGets(client.get, {
			"/music/playlists/1": {
				...ROAD_TRIP,
				isOwner: false,
				canEdit: false,
				visibility: "shared",
				owner: { userId: 2, username: "ben", profileName: "Ben" },
			},
		});
		renderWithClient(<PlaylistPage />);
		await screen.findByRole("list", { name: "Songs of Road trip" });
		expect(screen.queryByRole("button", { name: /^Move/ })).toBeNull();
		expect(screen.queryByRole("button", { name: /^Remove/ })).toBeNull();
		expect(screen.queryByRole("button", { name: "Edit" })).toBeNull();
		expect(screen.queryByRole("button", { name: "Delete" })).toBeNull();
		expect(screen.getByText("Playlist by Ben")).toBeTruthy();
	});

	test("the owner deletes the playlist after confirming", async () => {
		client.delete.mockResolvedValue({ data: null });
		renderWithClient(<PlaylistPage />);
		fireEvent.click(await screen.findByRole("button", { name: "Delete" }));
		const confirm = screen.getByRole("dialog", {
			name: "Delete this playlist?",
		});
		fireEvent.click(
			within(confirm).getByRole("button", { name: "Delete" }),
		);
		await waitFor(() =>
			expect(push).toHaveBeenCalledWith("/music/playlists"),
		);
		expect(client.delete).toHaveBeenCalledWith("/music/playlists/1");
	});

	test("editing a smart playlist sends its changed rules", async () => {
		routeGets(client.get, {
			"/music/playlists/1": {
				...playlistSummary(1, {
					name: "Fresh rock",
					kind: "smart",
					rules: {
						match: "all",
						conditions: [
							{ field: "genre", op: "includes", value: ["Rock"] },
						],
					},
					sort: "added",
					limit: 100,
				}),
				tracks: [trackCard(1)],
			},
		});
		client.post.mockResolvedValue({ data: { tracks: [], total: 0 } });
		client.patch.mockResolvedValue({ data: {} });
		renderWithClient(<PlaylistPage />);
		fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
		const dialog = screen.getByRole("dialog", { name: "Edit playlist" });
		expect(
			within(dialog).getByRole("button", { name: "Remove Rock" }),
		).toBeTruthy();
		fireEvent.click(
			within(dialog).getByRole("button", { name: "Add condition" }),
		);
		fireEvent.click(
			within(dialog).getByRole("button", {
				name: "Field of condition 2",
			}),
		);
		fireEvent.click(screen.getByRole("option", { name: "Liked" }));
		fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
		await waitFor(() => expect(client.patch).toHaveBeenCalled());
		expect(client.patch).toHaveBeenCalledWith("/music/playlists/1", {
			name: "Fresh rock",
			description: null,
			visibility: "private",
			sharedWith: [],
			rules: {
				match: "all",
				conditions: [
					{ field: "genre", op: "includes", value: ["Rock"] },
					{ field: "liked", op: "is", value: true },
				],
			},
			sort: "added",
			limit: 100,
		});
	});
});
