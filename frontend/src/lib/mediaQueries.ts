import type { QueryClient } from "@tanstack/react-query";

// Media types that own a detail page and appear in a library list.
export type LibraryMediaType =
	| "movie"
	| "show"
	| "anime"
	| "artist"
	| "album"
	| "track";

// The first query key segment of each media type's library list. The anime list and the
// anime detail page share the "anime" segment, so invalidating the list covers both.
const listKeyByType: Record<LibraryMediaType, string> = {
	movie: "movies",
	show: "shows",
	anime: "anime",
	artist: "artists",
	album: "albums",
	track: "tracks",
};

// Query keys for a show's seasons and each season's episodes. Both live under one
// family so invalidating showSeasonsKey(showId) also refetches every season's episodes.
export function showSeasonsKey(showId: number) {
	return ["show-seasons", showId] as const;
}

export function seasonEpisodesKey(showId: number, seasonNumber: number) {
	return ["show-seasons", showId, "episodes", seasonNumber] as const;
}

// Query key families scoped to one item, with the item id as the second segment. Detail
// pages that read the id from the route keep it as a string, so ids are compared as text.
const itemKeyFamiliesByType: Record<LibraryMediaType, string[]> = {
	movie: ["movie"],
	show: ["show", "show-seasons"],
	anime: ["anime", "anime-episodes", "anime-seasons"],
	artist: ["artist", "albums", "discography"],
	album: ["album", "tracks"],
	track: ["track"],
};

// Matches a key whose first segment is one of the families and whose second segment is
// the item id, whether the id was stored as a number or as a route string.
function isItemKey(
	queryKey: readonly unknown[],
	families: string[],
	mediaId: number | string,
) {
	return (
		families.includes(queryKey[0] as string) &&
		queryKey.length > 1 &&
		String(queryKey[1]) === String(mediaId)
	);
}

// Marks every cached view of one library item as stale. That covers its detail page and
// the keys scoped to it, its media type's library list, and the dashboard's recently added
// row and library counts, so a status change on one page shows on the others.
export function invalidateMediaItem(
	queryClient: QueryClient,
	mediaType: LibraryMediaType,
	mediaId: number | string,
) {
	const families = itemKeyFamiliesByType[mediaType];
	queryClient.invalidateQueries({
		predicate: (query) => isItemKey(query.queryKey, families, mediaId),
	});
	queryClient.invalidateQueries({ queryKey: [listKeyByType[mediaType]] });
	queryClient.invalidateQueries({ queryKey: ["recent-all"] });
	queryClient.invalidateQueries({ queryKey: ["stats"] });
}

// Marks the library lists of the given media types stale, along with the dashboard's
// recently added row and library counts, after items were added to them in bulk.
export function invalidateLibraryLists(
	queryClient: QueryClient,
	mediaTypes: LibraryMediaType[],
) {
	for (const mediaType of mediaTypes) {
		queryClient.invalidateQueries({ queryKey: [listKeyByType[mediaType]] });
	}
	queryClient.invalidateQueries({ queryKey: ["recent-all"] });
	queryClient.invalidateQueries({ queryKey: ["stats"] });
}
