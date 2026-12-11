import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import WatchBookmarks, {
	groupBookmarks,
} from "@/components/watch/WatchBookmarks";
import WatchClips from "@/components/watch/WatchClips";
import type { Bookmark, Clip } from "@/lib/api/playerExtras";
import { renderWithClient } from "../renderWithClient";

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
vi.mock("next/navigation", () => ({
	useRouter: () => ({ push: vi.fn(), replace: vi.fn(), back: vi.fn() }),
	usePathname: () => "/watch",
}));

const get = vi.mocked(api.get);
const post = vi.mocked(api.post);
const del = vi.mocked(api.delete);

function route(answers: Record<string, unknown>) {
	get.mockImplementation(async (url: string) => ({
		data: url in answers ? answers[url] : {},
	}));
}

function bookmark(overrides: Partial<Bookmark>): Bookmark {
	return {
		id: 1,
		mediaType: "movie",
		mediaId: 7,
		position: 3725,
		note: null,
		createdAt: "2026-11-02T10:00:00",
		title: "Night Train",
		showTitle: null,
		episodeCode: null,
		imagePath: null,
		...overrides,
	};
}

function clip(overrides: Partial<Clip>): Clip {
	return {
		id: 1,
		title: "The jump",
		mediaType: "movie",
		mediaId: 7,
		itemTitle: "Night Train",
		showTitle: null,
		episodeCode: null,
		imagePath: null,
		start: 600,
		duration: 42,
		status: "ready",
		progress: 1,
		error: null,
		sizeBytes: 1000,
		createdAt: null,
		owner: null,
		mine: true,
		fileUrl: "/clips/1.mp4",
		sharedWith: [],
		link: null,
		...overrides,
	};
}

beforeEach(() => {
	get.mockReset();
	post.mockReset();
	post.mockResolvedValue({ data: { frames: [] } });
	del.mockReset();
	del.mockResolvedValue({ data: undefined });
});

describe("Bookmarks page", () => {
	const episodeOne = bookmark({
		id: 2,
		mediaType: "episode",
		mediaId: 41,
		title: "Pilot",
		showTitle: "Harbor Lights",
		episodeCode: "S1E1",
		note: "The lighthouse scene",
	});
	const movie = bookmark({ id: 3 });
	const episodeTwo = bookmark({
		id: 4,
		mediaType: "episode",
		mediaId: 42,
		title: "Storm",
		showTitle: "Harbor Lights",
		episodeCode: "S1E2",
		position: 90,
	});

	test("groups bookmarks by show or movie in saved order", () => {
		const groups = groupBookmarks([episodeOne, movie, episodeTwo]);
		expect(groups.map((group) => group.title)).toEqual([
			"Harbor Lights",
			"Night Train",
		]);
		expect(groups[0].entries.map((entry) => entry.id)).toEqual([2, 4]);
		expect(groups[0].episodic).toBe(true);
	});

	test("shows cards per title with the time, note and actions", async () => {
		route({
			"/playback/bookmarks/recent": {
				bookmarks: [episodeOne, movie, episodeTwo],
				more: false,
			},
		});
		renderWithClient(<WatchBookmarks />);
		const show = await screen.findByRole("region", {
			name: "Harbor Lights",
		});
		expect(within(show).getByText("S1E1 · Pilot")).toBeTruthy();
		expect(within(show).getByText("The lighthouse scene")).toBeTruthy();
		const play = within(show).getAllByRole("link", {
			name: "Play from here",
		});
		expect(play[0].getAttribute("href")).toBe("/play/episode/41?t=3725");
		fireEvent.click(
			screen.getByRole("button", {
				name: "Remove bookmark at 1:02:05 in Night Train",
			}),
		);
		await waitFor(() =>
			expect(del).toHaveBeenCalledWith("/playback/bookmarks/3"),
		);
	});

	test("shows the frame at each bookmark over the still", async () => {
		route({
			"/playback/bookmarks/recent": {
				bookmarks: [movie, episodeTwo],
				more: false,
			},
		});
		post.mockResolvedValue({
			data: { frames: ["/stream/frames/5/3725.webp?v=a&t=b", null] },
		});
		const { container } = renderWithClient(<WatchBookmarks />);
		await waitFor(() =>
			expect(
				container.querySelectorAll("[data-frame-image]").length,
			).toBe(1),
		);
		expect(post).toHaveBeenCalledWith("/playback/frames", {
			items: [
				{ mediaType: "movie", mediaId: 7, at: 3725 },
				{ mediaType: "episode", mediaId: 42, at: 90 },
			],
		});
		const frame = container.querySelector("[data-frame-image]");
		expect(frame?.getAttribute("src")).toBe(
			"/stream/frames/5/3725.webp?v=a&t=b",
		);
		fireEvent.error(frame as Element);
		expect(container.querySelector("[data-frame-image]")).toBeNull();
	});

	test("shows a designed empty state", async () => {
		route({ "/playback/bookmarks/recent": { bookmarks: [], more: false } });
		renderWithClient(<WatchBookmarks />);
		expect(await screen.findByText("No bookmarks yet")).toBeTruthy();
		expect(
			screen.getByRole("link", { name: "Browse" }).getAttribute("href"),
		).toBe("/watch");
	});
});

describe("Clips page", () => {
	test("shows one designed state when there are no clips at all", async () => {
		route({
			"/playback/clips": {
				mine: [],
				shared: [],
				maxSeconds: 60,
				canCreate: true,
			},
		});
		renderWithClient(<WatchClips />);
		expect(await screen.findByText("No clips yet")).toBeTruthy();
		expect(screen.getByText(/Cut a clip of up to 60 seconds/)).toBeTruthy();
		expect(
			screen.getByText("Nobody shared a clip with you yet."),
		).toBeTruthy();
	});

	test("lists clips as cards and collapses the empty section", async () => {
		route({
			"/playback/clips": {
				mine: [clip({})],
				shared: [],
				maxSeconds: 60,
				canCreate: true,
			},
			"/playback/clips/people": { users: [] },
		});
		renderWithClient(<WatchClips />);
		expect(await screen.findByText("The jump")).toBeTruthy();
		expect(screen.getByText("0:42")).toBeTruthy();
		expect(screen.getByText("Nothing shared yet")).toBeTruthy();
		expect(
			screen.getByRole("button", { name: "Copy a link" }),
		).toBeTruthy();
		expect(
			screen.getByRole("button", { name: "Delete the clip The jump" }),
		).toBeTruthy();
	});

	test("names who shared a clip", async () => {
		route({
			"/playback/clips": {
				mine: [],
				shared: [clip({ id: 2, mine: false, owner: "riley" })],
				maxSeconds: 60,
				canCreate: true,
			},
		});
		renderWithClient(<WatchClips />);
		expect(await screen.findByText("Shared by riley")).toBeTruthy();
		expect(screen.getByText("No clips of yours yet")).toBeTruthy();
	});
});
