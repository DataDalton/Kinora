import { api } from "@/lib/api";

// Library types that can be moved onto another title.
export type MatchableType = "movie" | "show" | "anime";

export interface MatchCandidate {
	externalId: number;
	title: string | null;
	originalTitle: string | null;
	year: number | null;
	overview: string | null;
	// A TMDB image path, or a full address for anime.
	posterPath: string | null;
	// The title the item is matched to now.
	current: boolean;
	// The other library item that already holds this title.
	libraryId: number | null;
}

export interface MatchCandidates {
	// The text that was searched, taken from a file name when the request named none.
	query: string;
	candidates: MatchCandidate[];
}

export const LIBRARY_MATCH_QUERY_KEY = "library-match";

// Titles the item could be matched to. An empty query searches the name of its file.
export async function findMatches(
	mediaType: MatchableType,
	mediaId: number,
	query: string,
): Promise<MatchCandidates> {
	const response = await api.get(`/library-match/${mediaType}/${mediaId}`, {
		params: query ? { query } : undefined,
	});
	return response.data;
}

export async function changeMatch(
	mediaType: MatchableType,
	mediaId: number,
	externalId: number,
): Promise<{ id: number; title: string }> {
	const response = await api.post(`/library-match/${mediaType}/${mediaId}`, {
		externalId,
	});
	return response.data;
}
