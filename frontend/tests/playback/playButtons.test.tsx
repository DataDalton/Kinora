import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import {
	MoviePlayActions,
	ShowPlayButton,
} from "@/components/player/PlayButtons";
import SeasonEpisodeList from "@/components/SeasonEpisodeList";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => {
	const client = { get: vi.fn(), post: vi.fn(), put: vi.fn() };
	return { default: client, api: client };
});
vi.mock("next/image", () => ({
	default: ({ alt }: { alt: string }) => <span>{alt}</span>,
}));

const granted = new Set<string>();
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({
		hasPermission: (permission: string) => granted.has(permission),
	}),
}));

const get = vi.mocked(api.get);
const post = vi.mocked(api.post);

function progressAnswer(entries: Record<string, object>) {
	get.mockImplementation(async (url: string) => {
		if (url === "/playback/progress") return { data: entries };
		throw new Error(`unexpected ${url}`);
	});
}

function linkTo(name: RegExp | string) {
	return screen.getByRole("link", { name }).getAttribute("href");
}

beforeEach(() => {
	get.mockReset();
	post.mockReset();
	post.mockResolvedValue({ data: undefined });
	granted.clear();
	granted.add("movies.play");
	granted.add("shows.play");
});

describe("movie play buttons", () => {
	test("shows Play when nothing is watched yet", async () => {
		progressAnswer({});
		renderWithClient(<MoviePlayActions movieId={7} hasFile />);
		await waitFor(() => expect(get).toHaveBeenCalled());
		expect(linkTo("Play")).toBe("/play/movie/7");
		expect(
			screen.getByRole("button", { name: "Mark as watched" }),
		).toBeTruthy();
		expect(screen.queryByText(/Resume/)).toBeNull();
	});

	test("shows Resume with the saved time and a restart link", async () => {
		progressAnswer({
			"movie:7": {
				position: 3725,
				duration: 7200,
				watched: false,
				lastWatchedAt: null,
			},
		});
		renderWithClient(<MoviePlayActions movieId={7} hasFile />);
		expect(await screen.findByText("Resume from 1:02:05")).toBeTruthy();
		expect(linkTo(/Resume from/)).toBe("/play/movie/7");
		expect(linkTo("Play from the start")).toBe("/play/movie/7?t=0");
		expect(
			screen.getByRole("progressbar").getAttribute("aria-valuenow"),
		).toBe("52");
	});

	test("marks a watched movie as unwatched", async () => {
		progressAnswer({
			"movie:7": {
				position: 0,
				duration: 7200,
				watched: true,
				lastWatchedAt: null,
			},
		});
		renderWithClient(<MoviePlayActions movieId={7} hasFile />);
		fireEvent.click(
			await screen.findByRole("button", { name: "Mark as unwatched" }),
		);
		await waitFor(() =>
			expect(post).toHaveBeenCalledWith("/playback/watched", {
				mediaType: "movie",
				mediaId: 7,
				watched: false,
			}),
		);
		expect(linkTo("Play")).toBe("/play/movie/7");
	});

	test("leaves out Play without a file and everything without permission", async () => {
		progressAnswer({});
		const { unmount } = renderWithClient(
			<MoviePlayActions movieId={7} hasFile={false} />,
		);
		expect(screen.queryByRole("link")).toBeNull();
		expect(
			screen.getByRole("button", { name: "Mark as watched" }),
		).toBeTruthy();
		unmount();

		get.mockClear();
		granted.clear();
		const { container } = renderWithClient(
			<MoviePlayActions movieId={7} hasFile />,
		);
		expect(container.textContent).toBe("");
		expect(get).toHaveBeenCalledTimes(0);
	});
});

describe("show play button", () => {
	test("continues from the episode the user is up to", async () => {
		get.mockResolvedValueOnce({
			data: {
				mediaType: "episode",
				mediaId: 55,
				title: "S2E5",
				resumePosition: 300,
			},
		});
		renderWithClient(<ShowPlayButton showType="show" showId={3} />);
		expect(await screen.findByText("Continue S2E5")).toBeTruthy();
		expect(linkTo(/Continue/)).toBe("/play/episode/55");
		expect(get).toHaveBeenCalledWith("/playback/next/show/3");
	});

	test("starts an unwatched show with Play", async () => {
		get.mockResolvedValueOnce({
			data: {
				mediaType: "episode",
				mediaId: 50,
				title: "S1E1",
				resumePosition: 0,
			},
		});
		renderWithClient(<ShowPlayButton showType="show" showId={3} />);
		expect(await screen.findByText("Play S1E1")).toBeTruthy();
	});
});

describe("episode rows", () => {
	test("show play, progress and watched controls", async () => {
		get.mockImplementation(async (url: string) => {
			if (url === "/shows/3/seasons")
				return {
					data: {
						seasons: [
							{
								id: 1,
								season_number: 1,
								title: null,
								overview: null,
								poster_path: null,
								air_date: null,
								episode_count: 2,
								monitored: true,
							},
						],
						total_seasons: 1,
					},
				};
			if (url === "/shows/3/seasons/1/episodes")
				return {
					data: {
						episodes: [10, 11].map((id, position) => ({
							id,
							season_number: 1,
							episode_number: position + 1,
							title: `Episode ${id}`,
							overview: null,
							still_path: null,
							air_date: "2020-01-01",
							runtime: 40,
							monitored: true,
							has_file: id === 10,
							file_path: null,
							file_size: null,
							quality_detected: null,
						})),
					},
				};
			// The list reads the whole show's progress in one request.
			if (url === "/playback/progress/series/show/3")
				return {
					data: {
						"episode:10": {
							position: 600,
							duration: 2400,
							watched: false,
							lastWatchedAt: null,
						},
						"episode:11": {
							position: 0,
							duration: 2400,
							watched: true,
							lastWatchedAt: null,
						},
					},
				};
			throw new Error(`unexpected ${url}`);
		});
		renderWithClient(<SeasonEpisodeList showId={3} canPlay />);
		fireEvent.click(await screen.findByText("Season 1"));

		const resume = await screen.findByRole("link", {
			name: "Resume Episode 10",
		});
		expect(resume.getAttribute("href")).toBe("/play/episode/10");
		// Episode 11 has no file, so it has no play link.
		expect(screen.queryByRole("link", { name: /Episode 11/ })).toBeNull();
		expect(screen.getAllByRole("progressbar")).toHaveLength(1);
		expect(
			screen
				.getByRole("button", { name: "Mark as unwatched Episode 11" })
				.getAttribute("aria-pressed"),
		).toBe("true");
		expect(
			screen.getByRole("button", { name: "Mark as watched Episode 10" }),
		).toBeTruthy();
		expect(
			get.mock.calls.some(([url]) => url === "/playback/progress"),
		).toBe(false);
	});
});
