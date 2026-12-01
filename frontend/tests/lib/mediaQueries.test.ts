import { QueryClient } from "@tanstack/react-query";
import { describe, expect, test } from "vitest";
import {
	invalidateMediaItem,
	seasonEpisodesKey,
	showSeasonsKey,
} from "@/lib/mediaQueries";

// A client holding one fresh entry per key, so each test can see which ones went stale.
function seededClient(keys: readonly (readonly unknown[])[]) {
	const queryClient = new QueryClient();
	for (const key of keys) queryClient.setQueryData(key, { seeded: true });
	return queryClient;
}

function staleKeys(queryClient: QueryClient) {
	return queryClient
		.getQueryCache()
		.getAll()
		.filter((query) => query.isStale())
		.map((query) => JSON.stringify(query.queryKey))
		.sort();
}

describe("invalidateMediaItem", () => {
	test("a movie change reaches its detail, the movie list and the dashboard", () => {
		const queryClient = seededClient([
			["movie", 4],
			["movie", 5],
			["movies", 2, "all"],
			["recent-all"],
			["shows", 1, "all"],
		]);
		invalidateMediaItem(queryClient, "movie", 4);
		expect(staleKeys(queryClient)).toEqual(
			['["movie",4]', '["movies",2,"all"]', '["recent-all"]'].sort(),
		);
	});

	test("a show change also reaches its seasons and every season's episodes", () => {
		const queryClient = seededClient([
			["show", 7],
			["shows", 1, "wanted"],
			["recent-all"],
			showSeasonsKey(7),
			seasonEpisodesKey(7, 1),
			seasonEpisodesKey(7, 2),
			seasonEpisodesKey(8, 1),
		]);
		invalidateMediaItem(queryClient, "show", 7);
		const stale = staleKeys(queryClient);
		expect(stale).toContain(JSON.stringify(showSeasonsKey(7)));
		expect(stale).toContain(JSON.stringify(seasonEpisodesKey(7, 1)));
		expect(stale).toContain(JSON.stringify(seasonEpisodesKey(7, 2)));
		expect(stale).toContain('["shows",1,"wanted"]');
		expect(stale).not.toContain(JSON.stringify(seasonEpisodesKey(8, 1)));
	});

	test("an anime change reaches its episodes and seasons", () => {
		const queryClient = seededClient([
			["anime", 3],
			["anime", 1, "all"],
			["anime-episodes", 3],
			["anime-seasons", 3],
			["anime-episodes", 9],
		]);
		invalidateMediaItem(queryClient, "anime", 3);
		const stale = staleKeys(queryClient);
		expect(stale).toEqual(
			[
				'["anime",3]',
				'["anime",1,"all"]',
				'["anime-episodes",3]',
				'["anime-seasons",3]',
			].sort(),
		);
	});

	test("any library change reaches the dashboard counts", () => {
		const queryClient = seededClient([["stats"], ["shows", 1, "all"]]);
		invalidateMediaItem(queryClient, "movie", 4);
		expect(staleKeys(queryClient)).toEqual(['["stats"]']);
	});

	test("an artist id matches keys built from the route string", () => {
		const queryClient = seededClient([
			["artist", "5"],
			["albums", "5", "all"],
			["discography", "5", "album"],
			["artists", 1],
			["artist", "6"],
			["albums", "6", "all"],
			["discography", "6", "all"],
		]);
		invalidateMediaItem(queryClient, "artist", 5);
		expect(staleKeys(queryClient)).toEqual(
			[
				'["artist","5"]',
				'["albums","5","all"]',
				'["discography","5","album"]',
				'["artists",1]',
			].sort(),
		);
	});

	test("an album change reaches its track list", () => {
		const queryClient = seededClient([
			["album", "8"],
			["tracks", "8"],
			["tracks", "9"],
		]);
		invalidateMediaItem(queryClient, "album", 8);
		const stale = staleKeys(queryClient);
		expect(stale).toContain('["album","8"]');
		expect(stale).toContain('["tracks","8"]');
		expect(stale).not.toContain('["tracks","9"]');
	});

	test("a string id matches keys built from a parsed number", () => {
		const queryClient = seededClient([
			["movie", 4],
			["movie", 40],
		]);
		invalidateMediaItem(queryClient, "movie", "4");
		expect(staleKeys(queryClient)).toEqual(['["movie",4]']);
	});
});
