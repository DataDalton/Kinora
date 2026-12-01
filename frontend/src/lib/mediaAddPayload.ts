// Body of the add request for one search result, in the shape each library's create
// endpoint reads. Music ids from Deezer go in fields named for Deezer, so the backend can
// tell them apart from library ids and add a missing parent artist or album first.

export interface AddSelections {
	monitored: boolean;
	media_profile_id: number | null;
	root_folder_id: number | null;
}

export function buildMediaAddPayload(
	mediaType: string,
	details: any,
	selections: AddSelections,
): Record<string, unknown> {
	if (mediaType === "artist") {
		return {
			...selections,
			name: details.name || details.title,
			deezer_id: details.id,
			picture: details.picture,
			picture_medium: details.picture_medium,
			picture_big: details.picture_big,
			picture_xl: details.picture_xl || details.poster_path,
			nb_album: details.nb_album,
			nb_fan: details.nb_fan,
		};
	}
	if (mediaType === "album") {
		return {
			...selections,
			title: details.title || details.name,
			deezer_id: details.id,
			cover: details.cover || details.poster_path,
			cover_medium: details.cover_medium,
			cover_big: details.cover_big,
			cover_xl: details.cover_xl || details.poster_path,
			release_date: details.release_date,
			artist_deezer_id: details.artist?.id,
			artist_name: details.artist?.name,
			nb_tracks: details.nb_tracks,
			record_type: details.record_type,
			explicit_lyrics: details.explicit_lyrics,
		};
	}
	if (mediaType === "track") {
		return {
			...selections,
			title: details.title || details.name,
			deezer_id: details.id,
			duration: details.duration,
			track_position: details.track_position,
			disk_number: details.disk_number,
			isrc: details.isrc,
			explicit_lyrics: details.explicit_lyrics,
			preview: details.preview,
			artist_name: details.artist?.name,
			album_deezer_id: details.album?.id,
			album_title: details.album?.title,
		};
	}
	if (mediaType === "anime") {
		return { ...selections, anilist_id: details.id, add_sequels: true };
	}
	return { ...selections, tmdb_id: details.id };
}
