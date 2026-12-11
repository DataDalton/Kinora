import { vi } from "vitest";
import type { PlaylistSummary, TrackCard } from "@/lib/api/musicLibrary";

// Track cards and playlists as the listening routes return them, for music tests.

export function trackCard(
	id: number,
	changes: Partial<TrackCard> = {},
): TrackCard {
	return {
		id,
		title: `Song ${id}`,
		durationSeconds: 200,
		trackPosition: id,
		discNumber: 1,
		explicit: false,
		artistName: "Band",
		artistId: 4,
		albumId: 9,
		albumTitle: "Record",
		coverUrl: null,
		coverXlUrl: null,
		year: 2001,
		hasFile: true,
		liked: false,
		rating: null,
		playCount: 0,
		lastPlayedAt: null,
		analysis: null,
		gain: null,
		...changes,
	};
}

export function playlistSummary(
	id: number,
	changes: Partial<PlaylistSummary> = {},
): PlaylistSummary {
	return {
		id,
		name: `List ${id}`,
		description: null,
		kind: "manual",
		visibility: "private",
		rules: null,
		sort: null,
		limit: null,
		owner: { userId: 1, username: "ana", profileName: "Ana" },
		isOwner: true,
		canEdit: true,
		sharedWith: [],
		trackCount: 2,
		durationSeconds: 400,
		coverUrls: [],
		createdAt: null,
		updatedAt: null,
		...changes,
	};
}

// A mocked axios client whose get answers by path. Paths not listed answer an empty object.
export function routeGets(
	get: ReturnType<typeof vi.fn>,
	routes: Record<
		string,
		unknown | ((url: string, config?: unknown) => unknown)
	>,
) {
	get.mockImplementation(async (url: string, config?: unknown) => {
		const path = url.split("?")[0];
		const answer = routes[path];
		if (typeof answer === "function")
			return {
				data: await (answer as (u: string, c?: unknown) => unknown)(
					url,
					config,
				),
			};
		if (answer === undefined) return { data: {} };
		return { data: answer };
	});
}
