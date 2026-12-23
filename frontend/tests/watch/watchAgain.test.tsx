import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import WatchDetailView from "@/components/watch/WatchDetailView";
import { canResume, resumePercent } from "@/lib/playback/resume";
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
vi.mock("@/components/player/MusicPlayerContext", () => ({
	useMusicPlayer: () => ({ playQueue: vi.fn(), current: null }),
	useMusicProgress: () => ({ position: 0, duration: 0 }),
}));
vi.mock("@/components/toast/ToastProvider", () => ({
	useToast: () => ({ success: vi.fn(), error: vi.fn(), info: vi.fn() }),
}));
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({ hasPermission: () => false }),
}));

const get = vi.mocked(api.get);
const post = vi.mocked(api.post);

const FINISHED = { position: 3000, duration: 3000, watched: true };

function episode(id: number, season: number, number: number, extra = {}) {
	return {
		id,
		mediaType: "episode",
		seasonNumber: season,
		episodeNumber: number,
		title: `Part ${number}`,
		overview: null,
		stillPath: null,
		runtime: 50,
		airDate: "2020-01-01",
		progress: null,
		playable: true,
		...extra,
	};
}

function show(seasons: object[], extra = {}) {
	const detail = {
		title: "Harbor Lights",
		genres: [],
		playable: true,
		next: null,
		seasons,
		...extra,
	};
	get.mockImplementation(async (url: string) => ({
		data: url.startsWith("/watch/") ? detail : {},
	}));
}

async function menuOf(name: string) {
	fireEvent.click(await screen.findByRole("button", { name }));
	return screen.getByRole("menu");
}

function labels(menu: HTMLElement) {
	return within(menu)
		.getAllByRole("menuitem")
		.map((entry) => entry.textContent);
}

beforeEach(() => {
	get.mockReset();
	post.mockReset();
	post.mockResolvedValue({ data: { episodes: 2 } });
});

describe("what counts as resumable", () => {
	test("follows the server's rule and ignores the watched mark", () => {
		const saved = (position: number) => ({ position, duration: 1000 });
		expect(canResume(saved(59))).toBe(false);
		expect(canResume(saved(60))).toBe(true);
		expect(canResume(saved(899))).toBe(true);
		expect(canResume(saved(900))).toBe(false);
		expect(canResume(null)).toBe(false);
		expect(resumePercent(saved(500))).toBe(50);
		expect(resumePercent(FINISHED)).toBeNull();
	});
});

describe("watching again", () => {
	test("a watched movie played again offers Resume and stays watched", async () => {
		get.mockImplementation(async () => ({
			data: {
				title: "Night Train",
				genres: [],
				playable: true,
				progress: { position: 1800, duration: 6720, watched: true },
			},
		}));
		renderWithClient(<WatchDetailView mediaType="movie" id={7} />);
		expect(
			await screen.findByRole("link", { name: /Resume from 30:00/ }),
		).toBeTruthy();
		expect(
			screen
				.getByRole("button", { name: "Watched" })
				.getAttribute("aria-pressed"),
		).toBe("true");
	});

	test("a fully watched show plays again from its first episode", async () => {
		show(
			[
				{
					seasonNumber: 1,
					title: null,
					episodes: [episode(11, 1, 1, { progress: FINISHED })],
				},
			],
			{
				again: {
					mediaType: "episode",
					id: 11,
					title: "S1E1 Part 1",
					resumePosition: 0,
				},
			},
		);
		renderWithClient(<WatchDetailView mediaType="show" id={9} />);
		const link = await screen.findByRole("link", { name: "Play again" });
		expect(link.getAttribute("href")).toBe("/play/episode/11?t=0");
	});
});

describe("marking many episodes", () => {
	const seasons = [
		{
			seasonNumber: 1,
			title: null,
			episodes: [
				episode(11, 1, 1, { progress: FINISHED }),
				episode(12, 1, 2),
				episode(13, 1, 3, { playable: false, airDate: "2999-01-01" }),
			],
		},
	];

	test("the show, a season and up to an episode each take one request", async () => {
		show(seasons);
		renderWithClient(<WatchDetailView mediaType="show" id={9} />);

		fireEvent.click(
			within(await menuOf("More for Harbor Lights")).getByRole(
				"menuitem",
				{ name: "Mark all as watched" },
			),
		);
		await waitFor(() =>
			expect(post).toHaveBeenLastCalledWith("/playback/watched/series", {
				showType: "show",
				showId: 9,
				watched: true,
			}),
		);

		fireEvent.click(
			within(await menuOf("More for Season 1")).getByRole("menuitem", {
				name: "Mark season as unwatched",
			}),
		);
		await waitFor(() =>
			expect(post).toHaveBeenLastCalledWith("/playback/watched/series", {
				showType: "show",
				showId: 9,
				watched: false,
				seasonNumber: 1,
			}),
		);

		fireEvent.click(
			within(await menuOf("More for episode 2, Part 2")).getByRole(
				"menuitem",
				{ name: "Mark watched up to here" },
			),
		);
		await waitFor(() =>
			expect(post).toHaveBeenLastCalledWith("/playback/watched/series", {
				showType: "show",
				showId: 9,
				watched: true,
				upToEpisodeId: 12,
			}),
		);
		expect(post).toHaveBeenCalledTimes(3);
	});

	test("a choice that would change nothing is left out", async () => {
		show([
			{
				seasonNumber: 1,
				title: null,
				episodes: [
					episode(11, 1, 1, { progress: FINISHED }),
					episode(13, 1, 2, {
						playable: false,
						airDate: "2999-01-01",
					}),
				],
			},
		]);
		renderWithClient(<WatchDetailView mediaType="show" id={9} />);
		expect(labels(await menuOf("More for Season 1"))).toEqual([
			"Mark season as unwatched",
		]);
		fireEvent.keyDown(document, { key: "Escape" });
		// The first episode has nothing before it.
		expect(
			labels(await menuOf("More for episode 1, Part 1")).filter((entry) =>
				entry?.includes("up to here"),
			),
		).toEqual([]);
	});
});
