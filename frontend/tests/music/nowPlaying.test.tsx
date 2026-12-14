import {
	act,
	fireEvent,
	screen,
	waitFor,
	within,
} from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import MusicPlayerBar from "@/components/player/MusicPlayerBar";
import WatchMusicStrip from "@/components/watch/WatchMusicStrip";
import { activeLyricsLine } from "@/components/music/NowPlayingView";
import ReplayGainSetting from "@/components/music/ReplayGainSetting";
import { clearGainCache, onGainModeChange } from "@/lib/playback/replayGain";
import { renderWithClient } from "../renderWithClient";
import { routeGets } from "./musicFixtures";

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
const seek = vi.fn();
let position = 0;
vi.mock("@/components/player/MusicPlayerContext", () => ({
	useMusicPlayer: () => ({
		current: {
			id: 5,
			title: "Song 5",
			artist: "Band",
			album: "Record",
			albumId: 9,
			artistId: 4,
			artworkUrl: null,
		},
		queue: [{ id: 5 }],
		index: 0,
		playing: true,
		loading: false,
		error: null,
		seek,
		toggle: vi.fn(),
		next: vi.fn(),
		previous: vi.fn(),
		close: vi.fn(),
		pause: vi.fn(),
		playQueue: vi.fn(),
	}),
	useMusicProgress: () => ({ position, duration: 200 }),
}));
vi.mock("@/contexts/SidebarContext", () => ({
	useSidebar: () => ({ collapsed: false }),
}));
vi.mock("@/components/remote/PlayOnButton", () => ({ default: () => null }));
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({ hasPermission: () => true }),
}));

const client = vi.mocked(api);

const SYNCED = {
	source: "sidecar",
	synced: true,
	lines: [
		{ time: 1, text: "First line" },
		{ time: 10, text: "Second line" },
		{ time: 20, text: "Third line" },
	],
};

beforeEach(() => {
	vi.clearAllMocks();
	position = 0;
	routeGets(client.get, {
		"/music/tracks/5/lyrics": SYNCED,
		"/music/listening": {
			tracks: {
				"5": {
					liked: false,
					rating: 4,
					playCount: 3,
					lastPlayedAt: null,
				},
			},
			albums: {},
		},
		"/music/preferences": { replayGainMode: "track" },
	});
});

describe("synced lyrics", () => {
	test("finds the line being sung", () => {
		expect(activeLyricsLine(SYNCED.lines, 0)).toBe(-1);
		expect(activeLyricsLine(SYNCED.lines, 0.8)).toBe(0);
		expect(activeLyricsLine(SYNCED.lines, 12)).toBe(1);
		expect(activeLyricsLine(SYNCED.lines, 500)).toBe(2);
	});

	test("the bar opens the expanded view with the lyrics, highlights the sung line and seeks on a tap", async () => {
		position = 12;
		renderWithClient(<MusicPlayerBar />);
		fireEvent.click(
			screen.getByRole("button", { name: "Show lyrics and details" }),
		);
		const view = await screen.findByRole("dialog", { name: "Now playing" });
		// The view ends above the bar, which on a phone sits above the tab bar, and starts
		// below the phone navigation bar.
		expect(view.style.bottom).toBe(
			"calc(5rem + var(--tabbar) + var(--below-bars))",
		);
		expect(view.className).toContain("now-playing-below-nav");
		const lyrics = await within(view).findByRole("list", {
			name: "Lyrics",
		});
		const second = within(lyrics).getByRole("button", {
			name: "Second line",
		});
		expect(second.getAttribute("aria-current")).toBe("true");
		expect(
			within(lyrics)
				.getByRole("button", { name: "Third line" })
				.getAttribute("aria-current"),
		).toBeNull();
		fireEvent.click(
			within(lyrics).getByRole("button", { name: "Third line" }),
		);
		expect(seek).toHaveBeenCalledWith(20);

		// The profile's like, rating and plays of the song show beside the cover.
		expect(await within(view).findByText("3 plays")).toBeTruthy();
		expect(within(view).getByText("Record").getAttribute("href")).toBe(
			"/music/album/9",
		);
		expect(within(view).getByText("Band").getAttribute("href")).toBe(
			"/music/artist/4",
		);

		fireEvent.keyDown(document, { key: "Escape" });
		await waitFor(() =>
			expect(
				screen.queryByRole("dialog", { name: "Now playing" }),
			).toBeNull(),
		);
	});

	test("plain lyrics show as text and a song without lyrics says so", async () => {
		routeGets(client.get, {
			"/music/tracks/5/lyrics": {
				source: "embedded",
				synced: false,
				lines: [{ time: null, text: "Just words" }],
			},
		});
		const { unmount } = renderWithClient(<MusicPlayerBar />);
		fireEvent.click(
			screen.getByRole("button", { name: "Show lyrics and details" }),
		);
		expect(await screen.findByText("Just words")).toBeTruthy();
		expect(screen.queryByRole("button", { name: "Just words" })).toBeNull();
		unmount();

		routeGets(client.get, {
			"/music/tracks/5/lyrics": {
				source: null,
				synced: false,
				lines: [],
			},
		});
		renderWithClient(<MusicPlayerBar />);
		fireEvent.click(
			screen.getByRole("button", { name: "Show lyrics and details" }),
		);
		expect(
			await screen.findByText("No lyrics for this song."),
		).toBeTruthy();
	});

	test("Watch mode's music strip opens the same view with Watch links", async () => {
		renderWithClient(<WatchMusicStrip />);
		fireEvent.click(
			screen.getByRole("button", { name: "Show lyrics and details" }),
		);
		const view = await screen.findByRole("dialog", { name: "Now playing" });
		expect(
			await within(view).findByRole("list", { name: "Lyrics" }),
		).toBeTruthy();
		expect(within(view).getByText("Record").getAttribute("href")).toBe(
			"/watch/album/9",
		);
		fireEvent.click(
			screen.getAllByRole("button", {
				name: "Close the now playing view",
			})[0],
		);
		expect(
			screen.queryByRole("dialog", { name: "Now playing" }),
		).toBeNull();
	});
});

describe("ReplayGain setting", () => {
	test("saves the mode and forgets the gains read for the old one", async () => {
		client.put.mockResolvedValue({ data: { replayGainMode: "album" } });
		const changed = vi.fn();
		const stop = onGainModeChange(changed);
		renderWithClient(<ReplayGainSetting />);
		const button = await screen.findByRole("button", {
			name: "Music volume levelling",
		});
		await waitFor(() =>
			expect(button.textContent).toContain("Even out every song"),
		);
		fireEvent.click(button);
		await act(async () => {
			fireEvent.click(
				screen.getByRole("option", { name: /Even out albums/ }),
			);
		});
		expect(client.put).toHaveBeenCalledWith("/music/preferences", {
			replayGainMode: "album",
		});
		await waitFor(() => expect(changed).toHaveBeenCalled());
		await waitFor(() =>
			expect(button.textContent).toContain("Even out albums"),
		);
		stop();
		clearGainCache();
	});

	test("stays hidden when the server refuses the setting", async () => {
		routeGets(client.get, {
			"/music/preferences": () => {
				throw new Error("forbidden");
			},
		});
		const { container } = renderWithClient(<ReplayGainSetting />);
		await waitFor(() => expect(client.get).toHaveBeenCalled());
		await waitFor(() => expect(container.textContent).toBe(""));
	});
});
