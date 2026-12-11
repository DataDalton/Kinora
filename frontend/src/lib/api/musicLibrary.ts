import api from "../api";
import type { MusicTrack } from "@/components/player/MusicPlayerContext";

// Listening features of the music library under /music: playlists, smart rules, automatic
// playlists and mood mixes, radio, likes and ratings, ReplayGain, lyrics, soundtracks and
// folders. The server applies the profile's content filter to every list of tracks.

export const MUSIC_LIBRARY_KEY = "music-library";

export type GainMode = "off" | "track" | "album";

export interface TrackGain {
	mode: GainMode;
	// The gain the profile's mode applies, already limited by the peak, or null for none.
	gainDb: number | null;
	trackGain?: number | null;
	trackPeak?: number | null;
	albumGain?: number | null;
	albumPeak?: number | null;
	loudness?: number | null;
}

export interface TrackAnalysis {
	tempo: number | null;
	key: string | null;
	energy: number | null;
	danceability: number | null;
	moods: string[];
}

// One track as the listening routes return it.
export interface TrackCard {
	id: number;
	title: string;
	durationSeconds: number | null;
	trackPosition: number | null;
	discNumber: number | null;
	explicit: boolean;
	artistName: string | null;
	artistId: number | null;
	albumId: number | null;
	albumTitle: string | null;
	coverUrl: string | null;
	coverXlUrl: string | null;
	year: number | null;
	hasFile: boolean;
	liked: boolean;
	rating: number | null;
	playCount: number;
	lastPlayedAt: string | null;
	analysis: TrackAnalysis | null;
	gain: TrackGain | null;
}

export interface AlbumCard {
	id: number;
	title: string;
	artistId: number | null;
	artistName: string | null;
	coverUrl: string | null;
	coverXlUrl: string | null;
	year: number | null;
	explicit: boolean;
	hasFile: boolean;
	recordType: string | null;
}

export type PlaylistKind = "manual" | "smart";
export type PlaylistVisibility = "private" | "shared" | "collaborative";

export type SmartField =
	| "genre"
	| "artist"
	| "album"
	| "year"
	| "rating"
	| "liked"
	| "playCount"
	| "lastPlayed"
	| "addedDate"
	| "length"
	| "explicit"
	| "mood"
	| "tempo";

export type SmartOperator =
	| "includes"
	| "excludes"
	| "is"
	| "isNot"
	| "gte"
	| "lte"
	| "between"
	| "unrated"
	| "within"
	| "notWithin"
	| "never";

export type SmartValue = string[] | number | [number, number] | boolean | null;

export interface SmartCondition {
	field: SmartField;
	op: SmartOperator;
	value: SmartValue;
}

export interface SmartRules {
	match: "all" | "any";
	conditions: SmartCondition[];
}

export type SmartSort =
	| "random"
	| "added"
	| "title"
	| "artist"
	| "album"
	| "year"
	| "playCount"
	| "lastPlayed"
	| "rating"
	| "tempo"
	| "energy";

export interface PlaylistOwner {
	userId: number;
	username: string;
	profileName: string | null;
}

export interface PlaylistSummary {
	id: number;
	name: string;
	description: string | null;
	kind: PlaylistKind;
	visibility: PlaylistVisibility;
	rules: SmartRules | null;
	sort: SmartSort | null;
	limit: number | null;
	owner: PlaylistOwner;
	isOwner: boolean;
	canEdit: boolean;
	// Users the owner shares with. An empty list shares with everyone. Null for others.
	sharedWith: number[] | null;
	trackCount: number;
	durationSeconds: number;
	coverUrls: string[];
	createdAt: string | null;
	updatedAt: string | null;
}

export interface PlaylistEntry {
	entryId: number;
	position: number;
	addedAt: string | null;
	// User id of the account that added the entry.
	addedBy: number | null;
	track: TrackCard;
}

export interface PlaylistDetail extends PlaylistSummary {
	// Entries of a manual playlist, plain tracks of a smart one.
	tracks: PlaylistEntry[] | TrackCard[];
}

export interface PlaylistInput {
	name: string;
	description?: string | null;
	kind: PlaylistKind;
	visibility: PlaylistVisibility;
	rules?: SmartRules | null;
	sort?: SmartSort | null;
	limit?: number | null;
	trackIds?: number[];
	sharedWith?: number[];
}

// What an add to a playlist takes its tracks from.
export type PlaylistSource =
	| { trackIds: number[] }
	| { albumId: number }
	| { artistId: number }
	| { playlistId: number };

export interface UnmatchedLine {
	line: number;
	path: string | null;
	artist: string | null;
	title: string | null;
}

export interface ImportResult {
	playlist: PlaylistSummary;
	matched: number;
	unmatched: UnmatchedLine[];
}

export interface MixSummary {
	key: string;
	name: string;
	kind: "auto" | "mood";
	group?: "auto" | "mix";
	trackCount: number;
	coverUrls?: string[];
}

export interface TrackMix {
	key?: string;
	name: string;
	kind: string;
	tracks: TrackCard[];
}

export interface ListeningState {
	liked: boolean;
	rating: number | null;
	playCount: number;
	lastPlayedAt: string | null;
}

export interface ListeningMap {
	tracks: Record<string, ListeningState>;
	albums: Record<string, ListeningState>;
}

export interface LyricsLine {
	// Seconds from the start of the track, or null for plain lyrics.
	time: number | null;
	text: string;
}

export interface Lyrics {
	source: "sidecar" | "embedded" | null;
	synced: boolean;
	lines: LyricsLine[];
}

export interface SoundtrackTitle {
	mediaType: "movie" | "show";
	id: number;
	title: string;
	year: number | null;
	posterPath: string | null;
	source: string | null;
}

export interface MusicFolderRoot {
	id: number;
	name: string;
	path: string;
	trackCount: number;
}

export interface MusicFolder {
	name: string;
	path: string;
	trackCount: number;
}

export interface FolderListing {
	path: string;
	name: string;
	root: MusicFolderRoot;
	parent: string | null;
	folders: MusicFolder[];
	tracks: TrackCard[];
}

// Playlists

export async function listPlaylists(): Promise<{
	own: PlaylistSummary[];
	shared: PlaylistSummary[];
}> {
	const data = (await api.get("/music/playlists")).data;
	return { own: data?.own ?? [], shared: data?.shared ?? [] };
}

export async function getPlaylist(id: number): Promise<PlaylistDetail> {
	return (await api.get(`/music/playlists/${id}`)).data;
}

export async function createPlaylist(
	input: PlaylistInput,
): Promise<PlaylistDetail> {
	return (await api.post("/music/playlists", input)).data;
}

export async function updatePlaylist(
	id: number,
	changes: Partial<PlaylistInput>,
): Promise<PlaylistDetail> {
	return (await api.patch(`/music/playlists/${id}`, changes)).data;
}

export async function deletePlaylist(id: number): Promise<void> {
	await api.delete(`/music/playlists/${id}`);
}

export async function addToPlaylist(
	id: number,
	source: PlaylistSource,
	skipDuplicates = true,
): Promise<{ added: number; skipped: number }> {
	return (
		await api.post(`/music/playlists/${id}/tracks`, {
			...source,
			skipDuplicates,
		})
	).data;
}

export async function removeFromPlaylist(
	id: number,
	entryIds: number[],
): Promise<{ removed: number }> {
	const params = new URLSearchParams();
	for (const entryId of entryIds) params.append("entryId", String(entryId));
	return (
		await api.delete(`/music/playlists/${id}/tracks?${params.toString()}`)
	).data;
}

export async function reorderPlaylist(
	id: number,
	entryIds: number[],
): Promise<void> {
	await api.put(`/music/playlists/${id}/order`, { entryIds });
}

export async function moveInPlaylist(
	id: number,
	entryId: number,
	toIndex: number,
): Promise<void> {
	await api.post(`/music/playlists/${id}/move`, { entryId, toIndex });
}

export async function previewSmartPlaylist(
	rules: SmartRules,
	sort?: SmartSort | null,
	limit?: number | null,
): Promise<{ tracks: TrackCard[]; total: number }> {
	return (await api.post("/music/playlists/preview", { rules, sort, limit }))
		.data;
}

export async function importPlaylist(
	name: string,
	content: string,
	visibility: PlaylistVisibility,
): Promise<ImportResult> {
	return (
		await api.post("/music/playlists/import", { name, content, visibility })
	).data;
}

export async function exportPlaylist(
	id: number,
	pathStyle: "absolute" | "relative",
): Promise<Blob> {
	const response = await api.get(
		`/music/playlists/${id}/export?pathStyle=${pathStyle}`,
		{ responseType: "blob" },
	);
	return response.data as Blob;
}

// Automatic playlists, mood mixes and radio

export async function listAutoPlaylists(): Promise<{
	playlists: MixSummary[];
	moods: MixSummary[];
}> {
	const data = (await api.get("/music/auto-playlists")).data;
	return { playlists: data?.playlists ?? [], moods: data?.moods ?? [] };
}

export async function getAutoPlaylist(key: string): Promise<TrackMix> {
	return (
		await api.get(
			`/music/auto-playlists/${key.split("/").map(encodeURIComponent).join("/")}`,
		)
	).data;
}

export async function getMoodMix(mood: string): Promise<TrackMix> {
	return (await api.get(`/music/moods/${encodeURIComponent(mood)}`)).data;
}

export async function getRadio(
	seed: { trackId: number } | { artistId: number },
	length = 50,
): Promise<TrackMix> {
	const params =
		"trackId" in seed
			? { trackId: seed.trackId, length }
			: { artistId: seed.artistId, length };
	return (await api.get("/music/radio", { params })).data;
}

// The page of an automatic playlist or mood mix.
export function mixHref(mix: Pick<MixSummary, "key" | "kind">): string {
	return `/music/mixes/${mix.kind === "mood" ? "mood" : "auto"}/${encodeURIComponent(mix.key)}`;
}

// Likes, ratings and plays

export async function setRating(
	mediaType: "track" | "album",
	id: number,
	change: { liked?: boolean; rating?: number; clearRating?: boolean },
): Promise<{ liked: boolean; rating: number | null }> {
	return (await api.put(`/music/ratings/${mediaType}/${id}`, change)).data;
}

export async function getListening(
	trackIds: number[],
	albumIds: number[] = [],
): Promise<ListeningMap> {
	const params = new URLSearchParams();
	for (const id of trackIds) params.append("trackId", String(id));
	for (const id of albumIds) params.append("albumId", String(id));
	const data = (await api.get(`/music/listening?${params.toString()}`)).data;
	return { tracks: data?.tracks ?? {}, albums: data?.albums ?? {} };
}

export async function getLikedTracks(
	page = 1,
	limit = 100,
): Promise<{ tracks: TrackCard[]; total: number }> {
	const data = (
		await api.get("/music/liked/tracks", { params: { page, limit } })
	).data;
	return { tracks: data?.tracks ?? [], total: data?.total ?? 0 };
}

export async function getLikedAlbums(): Promise<AlbumCard[]> {
	return (await api.get("/music/liked/albums")).data?.albums ?? [];
}

export async function getRecentlyPlayed(limit = 50): Promise<TrackCard[]> {
	return (
		(await api.get("/music/recently-played", { params: { limit } })).data
			?.tracks ?? []
	);
}

// Preferences and track details

export async function getMusicPreferences(): Promise<{
	replayGainMode: GainMode;
}> {
	return (await api.get("/music/preferences")).data;
}

export async function setMusicPreferences(
	replayGainMode: GainMode,
): Promise<{ replayGainMode: GainMode }> {
	return (await api.put("/music/preferences", { replayGainMode })).data;
}

export async function getTrackGain(trackId: number): Promise<TrackGain> {
	return (await api.get(`/music/tracks/${trackId}/gain`)).data;
}

export async function getLyrics(trackId: number): Promise<Lyrics> {
	return (await api.get(`/music/tracks/${trackId}/lyrics`)).data;
}

// Soundtracks

export async function getSoundtracks(
	mediaType: "movie" | "show",
	id: number,
): Promise<AlbumCard[]> {
	return (await api.get(`/music/soundtracks/${mediaType}/${id}`)).data
		?.albums;
}

export async function getSoundtrackFor(
	albumId: number,
): Promise<SoundtrackTitle[]> {
	return (await api.get(`/music/albums/${albumId}/soundtrack-for`)).data
		?.titles;
}

export async function linkSoundtrack(
	albumId: number,
	mediaType: "movie" | "show",
	mediaId: number,
): Promise<void> {
	await api.put(`/music/albums/${albumId}/soundtrack-for`, {
		mediaType,
		mediaId,
	});
}

export async function unlinkSoundtrack(
	albumId: number,
	mediaType: "movie" | "show",
	mediaId: number,
): Promise<void> {
	await api.delete(
		`/music/albums/${albumId}/soundtrack-for/${mediaType}/${mediaId}`,
	);
}

// Folders

export async function getFolderRoots(): Promise<MusicFolderRoot[]> {
	return (await api.get("/music/folders")).data?.roots ?? [];
}

export async function browseFolder(path: string): Promise<FolderListing> {
	return (await api.get("/music/folders/browse", { params: { path } })).data;
}

// Queue entries

// A player queue entry for a track card, with the largest cover as artwork.
export function musicTrackFromCard(track: TrackCard): MusicTrack {
	return {
		id: track.id,
		title: track.title,
		artist: track.artistName,
		album: track.albumTitle,
		artworkUrl: track.coverXlUrl || track.coverUrl || null,
		duration: track.durationSeconds,
		albumId: track.albumId,
		artistId: track.artistId,
	};
}

// The playable tracks of a list as a player queue.
export function playableQueue(tracks: TrackCard[]): MusicTrack[] {
	return tracks.filter((track) => track.hasFile).map(musicTrackFromCard);
}

// The tracks of a playlist detail, whatever its kind.
export function playlistTracks(detail: PlaylistDetail): TrackCard[] {
	return (detail.tracks as Array<PlaylistEntry | TrackCard>).map((entry) =>
		"entryId" in entry ? entry.track : entry,
	);
}
