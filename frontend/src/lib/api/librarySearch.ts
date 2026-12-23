import { api } from "@/lib/api";

// One title of the library, as the quick search returns it, closest match first.
export interface LibraryMatch {
	id: number;
	title: string;
	media_type: "movie" | "show" | "anime" | "artist" | "album";
	// A TMDB path for movies and shows, a full address for everything else.
	poster_path: string | null;
	// The year, or the artist of an album.
	detail: string | null;
}

// Letters needed before the library is searched.
export const MIN_QUERY_LENGTH = 2;

export async function searchLibrary(
	query: string,
	limit: number,
	signal?: AbortSignal,
): Promise<LibraryMatch[]> {
	const response = await api.get("/library-search", {
		params: { query, limit },
		signal,
	});
	return response.data;
}
