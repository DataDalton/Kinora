// Genres and themes of library items, and the links between detail pages and the filtered lists.

// The libraries whose list page filters by genre.
export type GenreLibrary = "movies" | "shows" | "anime" | "music";

// Stored genres come as plain names or as {name} objects, depending on the provider.
export type StoredGenres =
	| (string | { id?: number; name?: string | null } | null)[]
	| string
	| null
	| undefined;

// Most theme chips a detail page shows.
export const MAX_THEME_CHIPS = 12;

// Query parameter of the list pages that holds the chosen genres, repeated once per genre.
export const GENRE_PARAM = "genre";

// Distinct genre names of a stored genres value, in their order.
export function genreNames(genres: StoredGenres): string[] {
	let list: unknown = genres;
	if (typeof genres === "string") {
		try {
			list = JSON.parse(genres);
		} catch {
			return [];
		}
	}
	if (!Array.isArray(list)) return [];
	const names: string[] = [];
	for (const entry of list) {
		const name =
			typeof entry === "string"
				? entry
				: entry && typeof entry === "object"
					? (entry as { name?: unknown }).name
					: null;
		if (
			typeof name === "string" &&
			name.trim() &&
			!names.includes(name.trim())
		) {
			names.push(name.trim());
		}
	}
	return names;
}

// Theme names of a keywords value, at most MAX_THEME_CHIPS.
export function themeNames(keywords: unknown): string[] {
	if (!Array.isArray(keywords)) return [];
	return genreNames(keywords as StoredGenres).slice(0, MAX_THEME_CHIPS);
}

// The list page of a library filtered by one genre. Albums open the albums view of the music page.
export function genreListHref(
	library: GenreLibrary,
	genre: string,
	view?: "artists" | "albums",
): string {
	const params = new URLSearchParams();
	if (library === "music" && view === "albums") params.set("view", "albums");
	params.set(GENRE_PARAM, genre);
	return `/${library}?${params.toString()}`;
}

// The genres a list page was opened with, read from a query string.
export function genresFromSearch(search: string): string[] {
	const params = new URLSearchParams(search);
	return genreNames(params.getAll(GENRE_PARAM));
}

// A query string with its genre parameters replaced by genres, other parameters kept.
export function searchWithGenres(search: string, genres: string[]): string {
	const params = new URLSearchParams(search);
	params.delete(GENRE_PARAM);
	for (const genre of genres) params.append(GENRE_PARAM, genre);
	const text = params.toString();
	return text ? `?${text}` : "";
}

// Axios writes array parameters as genre[]=a by default. This writes genre=a&genre=b, the form
// the list endpoints read a repeated parameter in.
export const REPEATED_PARAMS = { indexes: null } as const;
