// The address of a poster or cover. Movies and shows store a TMDB path, while anime, artists
// and albums store a full address.
export function posterUrl(
	path: string | null | undefined,
	size: "w92" | "w500" = "w500",
): string | null {
	if (!path) return null;
	return /^https?:\/\//.test(path)
		? path
		: `https://image.tmdb.org/t/p/${size}${path}`;
}

export const PLACEHOLDER_POSTER = "/placeholder-poster.svg";
