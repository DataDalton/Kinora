import api from "../api";
import type { MusicTrack } from "@/components/player/MusicPlayerContext";

// The fields of a library track the music player shows.
export interface LibraryTrack {
	id: number;
	title: string;
	duration?: number | null;
	artist_name?: string | null;
	album_title?: string | null;
	album_cover?: string | null;
	album_cover_medium?: string | null;
	album_cover_big?: string | null;
	album_cover_xl?: string | null;
}

export async function getLibraryTrack(trackId: number): Promise<LibraryTrack> {
	const response = await api.get<LibraryTrack>(`/music/tracks/${trackId}`);
	return response.data;
}

// A queue entry for a library track, with the largest album cover as its artwork.
export function musicTrackFromLibrary(track: LibraryTrack): MusicTrack {
	return {
		id: track.id,
		title: track.title,
		artist: track.artist_name ?? null,
		album: track.album_title ?? null,
		artworkUrl:
			track.album_cover_xl ||
			track.album_cover_big ||
			track.album_cover_medium ||
			track.album_cover ||
			null,
		duration: track.duration ?? null,
	};
}
