import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import { LikeButton, RatingStars } from "@/components/music/Listening";
import { MusicItemMenu } from "@/components/music/MusicActions";
import { ListeningPanel } from "@/components/music/ItemListening";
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
const playQueue = vi.fn();
vi.mock("@/components/player/MusicPlayerContext", () => ({
	useMusicPlayer: () => ({ playQueue, current: null, playing: false }),
}));
const granted = new Set<string>(["music.play", "music.view"]);
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({
		hasPermission: (permission: string) => granted.has(permission),
	}),
}));

const client = vi.mocked(api);

beforeEach(() => {
	vi.clearAllMocks();
	granted.clear();
	granted.add("music.play");
	granted.add("music.view");
	routeGets(client.get, {
		"/music/playlists": {
			own: [
				playlistSummary(1, { name: "Road trip" }),
				playlistSummary(2, { name: "Smart one", kind: "smart" }),
			],
			shared: [
				playlistSummary(3, {
					name: "Team mix",
					isOwner: false,
					canEdit: true,
					visibility: "collaborative",
				}),
				playlistSummary(4, {
					name: "Read only",
					isOwner: false,
					canEdit: false,
					visibility: "shared",
				}),
			],
		},
		"/music/radio": {
			name: "Radio",
			kind: "radio",
			tracks: [
				trackCard(5),
				trackCard(6, { hasFile: false }),
				trackCard(7),
			],
		},
		"/music/listening": {
			tracks: {
				"5": {
					liked: true,
					rating: 3,
					playCount: 12,
					lastPlayedAt: null,
				},
			},
			albums: {},
		},
	});
});

describe("likes and ratings", () => {
	test("liking a track saves it and shows it at once", async () => {
		client.put.mockResolvedValue({ data: { liked: true, rating: null } });
		renderWithClient(
			<LikeButton
				mediaType="track"
				id={5}
				title="Song 5"
				liked={false}
			/>,
		);
		fireEvent.click(screen.getByRole("button", { name: "Like Song 5" }));
		expect(
			screen
				.getByRole("button", { name: "Unlike Song 5" })
				.getAttribute("aria-pressed"),
		).toBe("true");
		expect(client.put).toHaveBeenCalledWith("/music/ratings/track/5", {
			liked: true,
		});
	});

	test("a failed like goes back to what it was", async () => {
		client.put.mockRejectedValue(new Error("offline"));
		renderWithClient(
			<LikeButton mediaType="album" id={9} title="Record" liked />,
		);
		fireEvent.click(screen.getByRole("button", { name: "Unlike Record" }));
		await waitFor(() =>
			expect(
				screen.getByRole("button", { name: "Unlike Record" }),
			).toBeTruthy(),
		);
	});

	test("stars rate from 1 to 5, clear on a second click and follow the arrow keys", async () => {
		client.put.mockImplementation(async (_url, body) => ({
			data: {
				liked: false,
				rating: (body as { rating?: number }).rating ?? null,
			},
		}));
		renderWithClient(
			<RatingStars
				mediaType="album"
				id={9}
				title="Record"
				rating={null}
			/>,
		);
		const group = screen.getByRole("radiogroup", {
			name: "Rating of Record",
		});
		fireEvent.click(within(group).getByRole("radio", { name: "4 stars" }));
		expect(client.put).toHaveBeenLastCalledWith("/music/ratings/album/9", {
			rating: 4,
		});
		await waitFor(() =>
			expect(
				within(group)
					.getByRole("radio", { name: "4 stars" })
					.getAttribute("aria-checked"),
			).toBe("true"),
		);

		fireEvent.keyDown(group, { key: "ArrowRight" });
		expect(client.put).toHaveBeenLastCalledWith("/music/ratings/album/9", {
			rating: 5,
		});
		await waitFor(() =>
			expect(
				within(group)
					.getByRole("radio", { name: "5 stars" })
					.getAttribute("aria-checked"),
			).toBe("true"),
		);

		fireEvent.click(within(group).getByRole("radio", { name: "5 stars" }));
		expect(client.put).toHaveBeenLastCalledWith("/music/ratings/album/9", {
			clearRating: true,
		});
	});

	test("the track panel reads the profile's like, rating and plays", async () => {
		renderWithClient(
			<ListeningPanel kind="track" id={5} title="Song 5" albumId={9} />,
		);
		expect(await screen.findByText("12 plays")).toBeTruthy();
		expect(
			screen.getByRole("button", { name: "Unlike Song 5" }),
		).toBeTruthy();
		expect(
			screen
				.getByRole("radio", { name: "3 stars" })
				.getAttribute("aria-checked"),
		).toBe("true");
		expect(client.get).toHaveBeenCalledWith("/music/listening?trackId=5");
	});

	test("nothing shows without permission to play music", () => {
		granted.delete("music.play");
		const { container } = renderWithClient(
			<ListeningPanel kind="album" id={9} title="Record" />,
		);
		expect(container.textContent).toBe("");
	});
});

describe("music item menu", () => {
	test("adds an album to a playlist the profile may change", async () => {
		client.post.mockResolvedValue({ data: { added: 10, skipped: 2 } });
		const { container } = renderWithClient(
			<MusicItemMenu
				item={{ kind: "album", id: 9, title: "Record", artistId: 4 }}
			/>,
		);
		fireEvent.click(
			screen.getByRole("button", { name: "More for Record" }),
		);
		const menu = screen.getByRole("menu", { name: "Actions for Record" });
		// An album has no radio, but links to its artist.
		expect(within(menu).queryByText("Start song radio")).toBeNull();
		expect(within(menu).getByText("Go to artist")).toBeTruthy();
		fireEvent.click(within(menu).getByText("Add to playlist"));

		const dialog = await screen.findByRole("dialog", {
			name: "Add Record to a playlist",
		});
		// A list row clips what it holds, so the dialog opens outside it.
		expect(container.contains(dialog)).toBe(false);
		const list = await within(dialog).findByRole("list", {
			name: "Playlists",
		});
		// Smart playlists and playlists shared without editing are left out.
		expect(within(list).getByText("Road trip")).toBeTruthy();
		expect(within(list).getByText("Team mix")).toBeTruthy();
		expect(within(list).queryByText("Smart one")).toBeNull();
		expect(within(list).queryByText("Read only")).toBeNull();

		fireEvent.click(within(list).getByText("Team mix"));
		expect(
			await within(dialog).findByText(
				"Added 10 songs to Team mix. 2 songs were already there.",
			),
		).toBeTruthy();
		expect(client.post).toHaveBeenCalledWith("/music/playlists/3/tracks", {
			albumId: 9,
			skipDuplicates: true,
		});

		fireEvent.keyDown(document, { key: "Escape" });
		await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
	});

	test("makes a new playlist and adds a track to it", async () => {
		client.post.mockImplementation(async (url: string) =>
			url === "/music/playlists"
				? {
						data: {
							...playlistSummary(11, { name: "Fresh" }),
							tracks: [],
						},
					}
				: { data: { added: 1, skipped: 0 } },
		);
		renderWithClient(
			<MusicItemMenu item={{ kind: "track", id: 5, title: "Song 5" }} />,
		);
		fireEvent.click(
			screen.getByRole("button", { name: "More for Song 5" }),
		);
		fireEvent.click(screen.getByText("Add to playlist"));
		const dialog = await screen.findByRole("dialog");
		fireEvent.change(within(dialog).getByLabelText("New playlist name"), {
			target: { value: "Fresh" },
		});
		fireEvent.click(within(dialog).getByRole("button", { name: "Create" }));
		expect(
			await within(dialog).findByText("Added 1 song to Fresh."),
		).toBeTruthy();
		expect(client.post).toHaveBeenCalledWith("/music/playlists", {
			name: "Fresh",
			kind: "manual",
			visibility: "private",
		});
		expect(client.post).toHaveBeenCalledWith("/music/playlists/11/tracks", {
			trackIds: [5],
			skipDuplicates: true,
		});
	});

	test("starts a song radio with the playable songs", async () => {
		renderWithClient(
			<MusicItemMenu
				item={{ kind: "track", id: 5, title: "Song 5", albumId: 9 }}
			/>,
		);
		fireEvent.click(
			screen.getByRole("button", { name: "More for Song 5" }),
		);
		fireEvent.click(screen.getByText("Start song radio"));
		await waitFor(() => expect(playQueue).toHaveBeenCalled());
		expect(client.get).toHaveBeenCalledWith("/music/radio", {
			params: { trackId: 5, length: 50 },
		});
		const [queue, start] = playQueue.mock.calls[0];
		expect(queue.map((track: { id: number }) => track.id)).toEqual([5, 7]);
		expect(start).toBe(0);
		await waitFor(() => expect(screen.queryByRole("menu")).toBeNull());
	});

	test("an artist radio from the artist page panel", async () => {
		renderWithClient(<ListeningPanel kind="artist" id={4} title="Band" />);
		fireEvent.click(screen.getByRole("button", { name: "Artist radio" }));
		await waitFor(() => expect(playQueue).toHaveBeenCalled());
		expect(client.get).toHaveBeenCalledWith("/music/radio", {
			params: { artistId: 4, length: 50 },
		});
	});

	test("a radio without songs says so and keeps the menu open", async () => {
		routeGets(client.get, { "/music/radio": { tracks: [] } });
		renderWithClient(
			<MusicItemMenu item={{ kind: "artist", id: 4, title: "Band" }} />,
		);
		fireEvent.click(screen.getByRole("button", { name: "More for Band" }));
		fireEvent.click(screen.getByText("Start artist radio"));
		expect(
			await screen.findByText(
				"No songs in the library to play on this radio yet.",
			),
		).toBeTruthy();
		expect(playQueue).not.toHaveBeenCalled();
	});

	test("arrow keys move through the menu and Escape closes it", async () => {
		renderWithClient(
			<MusicItemMenu
				item={{
					kind: "track",
					id: 5,
					title: "Song 5",
					albumId: 9,
					artistId: 4,
				}}
			/>,
		);
		fireEvent.click(
			screen.getByRole("button", { name: "More for Song 5" }),
		);
		const items = screen.getAllByRole("menuitem");
		await waitFor(() => expect(document.activeElement).toBe(items[0]));
		fireEvent.keyDown(screen.getByRole("menu"), { key: "ArrowDown" });
		expect(document.activeElement).toBe(items[1]);
		fireEvent.keyDown(screen.getByRole("menu"), { key: "ArrowUp" });
		fireEvent.keyDown(screen.getByRole("menu"), { key: "ArrowUp" });
		expect(document.activeElement).toBe(items[items.length - 1]);
		fireEvent.keyDown(document, { key: "Escape" });
		expect(screen.queryByRole("menu")).toBeNull();
	});
});
