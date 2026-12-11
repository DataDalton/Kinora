import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import AlbumDetailPage from "@/app/music/album/[id]/page";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => {
	const client = {
		get: vi.fn(),
		post: vi.fn(),
		put: vi.fn(),
		delete: vi.fn(),
	};
	return { default: client, api: client };
});
vi.mock("next/navigation", () => ({
	useParams: () => ({ id: "7" }),
	useRouter: () => ({ push: vi.fn() }),
}));
vi.mock("next/image", () => ({
	default: ({ alt }: { alt: string }) => <span>{alt}</span>,
}));
const granted = new Set<string>();
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({
		canManage: () => false,
		hasPermission: (permission: string) => granted.has(permission),
	}),
}));
const playQueue = vi.fn();
vi.mock("@/components/player/MusicPlayerContext", () => ({
	useMusicPlayer: () => ({ playQueue, current: null, playing: false }),
}));
vi.mock("@/components/InteractiveSearchModal", () => ({ default: () => null }));
vi.mock("@/components/ManualImportModal", () => ({ default: () => null }));
vi.mock("@/components/MonitoringOptionsDropdown", () => ({
	default: () => null,
}));
vi.mock("@/components/DownloadHistoryPanel", () => ({ default: () => null }));
vi.mock("@/components/FileQualityInfo", () => ({ default: () => null }));
vi.mock("@/components/TagsEditor", () => ({ default: () => null }));

const client = vi.mocked(api);

function track(position: number) {
	return {
		id: 70 + position,
		title: `Track ${position}`,
		duration: 60,
		track_position: position,
		disk_number: 1,
		preview: null,
		has_file: true,
		explicit_lyrics: false,
		artist_name: "Artist",
	};
}

beforeEach(() => {
	vi.clearAllMocks();
	granted.clear();
	for (const permission of ["music.play", "music.view"])
		granted.add(permission);
	client.get.mockImplementation(async (url: string) => {
		if (url === "/music/albums/7/tracks")
			return { data: [track(1), track(2)] };
		if (url === "/music/albums/7")
			return {
				data: {
					id: 7,
					title: "Long Album",
					artist_id: 3,
					artist_name: "Artist",
					nb_tracks: 2,
					status: "downloaded",
					monitored: true,
					has_file: true,
				},
			};
		if (url.startsWith("/music/listening?trackId="))
			return {
				data: {
					tracks: {
						"71": {
							liked: true,
							rating: null,
							playCount: 7,
							lastPlayedAt: null,
						},
					},
					albums: {},
				},
			};
		if (url === "/music/listening?albumId=7")
			return {
				data: {
					tracks: {},
					albums: {
						"7": {
							liked: false,
							rating: 5,
							playCount: 0,
							lastPlayedAt: null,
						},
					},
				},
			};
		if (url === "/music/albums/7/soundtrack-for")
			return {
				data: {
					titles: [
						{
							mediaType: "show",
							id: 2,
							title: "Miami Vice",
							year: 1984,
							posterPath: null,
							source: "tmdb",
						},
					],
				},
			};
		return { data: [] };
	});
});

describe("album page listening", () => {
	test("shows the album's rating, each track's like and plays, and the titles it is the soundtrack for", async () => {
		renderWithClient(<AlbumDetailPage />);
		const panel = await screen.findByRole("group", {
			name: "Your listening of Long Album",
		});
		await waitFor(() =>
			expect(
				within(panel)
					.getByRole("radio", { name: "5 stars" })
					.getAttribute("aria-checked"),
			).toBe("true"),
		);
		expect(
			await screen.findByRole("button", { name: "Unlike Track 1" }),
		).toBeTruthy();
		expect(
			screen.getByRole("button", { name: "Like Track 2" }),
		).toBeTruthy();
		expect(screen.getByText("7 plays")).toBeTruthy();
		expect(client.get).toHaveBeenCalledWith(
			"/music/listening?trackId=71&trackId=72",
		);

		const soundtrack = await screen.findByRole("region", {
			name: "Soundtrack for",
		});
		expect(
			(await within(soundtrack).findByText("Miami Vice (1984)"))
				.closest("a")
				?.getAttribute("href"),
		).toBe("/shows/2");

		// Playing a track queues the album with links back to it.
		fireEvent.click(screen.getByRole("button", { name: "Play Track 2" }));
		expect(playQueue.mock.calls[0][0][1]).toMatchObject({
			id: 72,
			albumId: 7,
			artistId: 3,
		});
	});

	test("without permission to play music there are no listening controls", async () => {
		granted.delete("music.play");
		renderWithClient(<AlbumDetailPage />);
		expect(await screen.findByText("Track 2")).toBeTruthy();
		expect(screen.queryByText("Yours")).toBeNull();
		expect(screen.queryByRole("button", { name: /Like Track/ })).toBeNull();
		expect(
			client.get.mock.calls.some(([url]) =>
				String(url).startsWith("/music/listening"),
			),
		).toBe(false);
	});
});
