import axios from "axios";
import api from "../api";
import type { DeviceCapabilities } from "../playback/capabilities";

export type VideoMediaType = "movie" | "episode" | "anime_episode";

export interface Bookmark {
	id: number;
	mediaType: VideoMediaType;
	mediaId: number;
	// Seconds into the item.
	position: number;
	note: string | null;
	createdAt: string | null;
	// Set in the list of every bookmark.
	title?: string | null;
	showTitle?: string | null;
	episodeCode?: string | null;
	imagePath?: string | null;
}

export interface ClipPerson {
	id: number;
	username: string;
}

export interface Clip {
	id: number;
	title: string | null;
	mediaType: VideoMediaType;
	mediaId: number;
	itemTitle: string | null;
	showTitle: string | null;
	episodeCode: string | null;
	imagePath: string | null;
	start: number;
	duration: number;
	status: "queued" | "ready" | "failed";
	progress: number;
	error: string | null;
	sizeBytes: number | null;
	createdAt: string | null;
	owner: string | null;
	mine: boolean;
	// Plays the finished clip, null until it is ready.
	fileUrl: string | null;
	sharedWith: ClipPerson[];
	// The open expiring link, a path on this site, or null.
	link: { path: string; expiresAt: string } | null;
}

export interface ClipList {
	mine: Clip[];
	shared: Clip[];
	maxSeconds: number;
	canCreate: boolean;
}

export interface PublicClip {
	id: number;
	title: string | null;
	itemTitle: string | null;
	showTitle: string | null;
	episodeCode: string | null;
	duration: number;
	status: Clip["status"];
	fileUrl: string | null;
	expiresAt: string;
}

export interface CinemaTrailer {
	mediaType: "movie" | "show" | "anime";
	id: number;
	title: string;
	trailerKey: string;
	backdropPath: string | null;
	posterPath: string | null;
}

export interface PrefetchAnswer {
	method: string | null;
	firstBytesUrl: string | null;
	bytes?: number;
	prepared: boolean;
}

export const CLIPS_QUERY_KEY = ["playback", "clips"];
export const BOOKMARKS_QUERY_KEY = ["playback", "bookmarks"];
export const CLIP_PERMISSION = "playback.clips";

export async function getItemBookmarks(
	mediaType: VideoMediaType,
	mediaId: number,
): Promise<Bookmark[]> {
	const response = await api.get("/playback/bookmarks", {
		params: { mediaType, mediaId },
	});
	return response.data?.bookmarks ?? [];
}

export async function getRecentBookmarks(
	offset = 0,
	limit = 50,
): Promise<{ bookmarks: Bookmark[]; more: boolean }> {
	const response = await api.get("/playback/bookmarks/recent", {
		params: { offset, limit },
	});
	return {
		bookmarks: response.data?.bookmarks ?? [],
		more: Boolean(response.data?.more),
	};
}

export async function addBookmark(
	mediaType: VideoMediaType,
	mediaId: number,
	position: number,
	note: string | null,
): Promise<Bookmark> {
	const response = await api.post("/playback/bookmarks", {
		mediaType,
		mediaId,
		position,
		note,
	});
	return response.data;
}

export async function updateBookmarkNote(
	id: number,
	note: string | null,
): Promise<Bookmark> {
	const response = await api.patch(`/playback/bookmarks/${id}`, { note });
	return response.data;
}

export async function deleteBookmark(id: number): Promise<void> {
	await api.delete(`/playback/bookmarks/${id}`);
}

export async function getCinemaTrailers(
	movieId: number,
): Promise<CinemaTrailer[]> {
	const response = await api.get(`/playback/cinema/${movieId}`);
	return response.data?.trailers ?? [];
}

export async function prefetchStart(
	mediaType: VideoMediaType,
	mediaId: number,
	capabilities: DeviceCapabilities,
): Promise<PrefetchAnswer> {
	const response = await api.post("/playback/prefetch", {
		mediaType,
		mediaId,
		capabilities,
	});
	return response.data;
}

export async function getClips(): Promise<ClipList> {
	const response = await api.get("/playback/clips");
	return {
		mine: response.data?.mine ?? [],
		shared: response.data?.shared ?? [],
		maxSeconds: Number(response.data?.maxSeconds ?? 60),
		canCreate: Boolean(response.data?.canCreate),
	};
}

export async function getClip(id: number): Promise<Clip> {
	const response = await api.get(`/playback/clips/${id}`);
	return response.data;
}

export async function createClip(input: {
	mediaType: VideoMediaType;
	mediaId: number;
	fileId?: number;
	start: number;
	duration: number;
	title?: string | null;
}): Promise<Clip> {
	const response = await api.post("/playback/clips", input);
	return response.data;
}

export async function deleteClip(id: number): Promise<void> {
	await api.delete(`/playback/clips/${id}`);
}

export async function openClipLink(id: number, hours: number): Promise<Clip> {
	const response = await api.post(`/playback/clips/${id}/link`, { hours });
	return response.data;
}

export async function closeClipLink(id: number): Promise<Clip> {
	const response = await api.delete(`/playback/clips/${id}/link`);
	return response.data;
}

export async function shareClip(id: number, userId: number): Promise<Clip> {
	const response = await api.post(`/playback/clips/${id}/shares`, {
		userId,
	});
	return response.data;
}

export async function unshareClip(id: number, userId: number): Promise<Clip> {
	const response = await api.delete(`/playback/clips/${id}/shares/${userId}`);
	return response.data;
}

export async function getClipPeople(): Promise<ClipPerson[]> {
	const response = await api.get("/playback/clips/people");
	return response.data?.users ?? [];
}

// Expiring links open without an account, so they skip the signed-in client and its sign-in redirects.
const publicClient = axios.create({
	baseURL: process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000/api/v1",
});

export async function getPublicClip(token: string): Promise<PublicClip> {
	const response = await publicClient.get(
		`/clips/link/${encodeURIComponent(token)}`,
	);
	return response.data;
}

// The full address of a clip link path, for copying.
export function clipLinkUrl(path: string): string {
	const origin = typeof window !== "undefined" ? window.location.origin : "";
	return `${origin}${path}`;
}

// One moment of an item, for a picture of the frame shown at that second.
export interface FrameMoment {
	mediaType: VideoMediaType;
	mediaId: number;
	// Seconds into the item.
	at: number;
}

// Most moments the server reads in one request.
export const FRAME_BATCH_SIZE = 60;

// Stream links of the frames at each moment, in order. null where the server has no picture to offer.
export async function getFrameLinks(
	moments: FrameMoment[],
): Promise<(string | null)[]> {
	if (moments.length === 0) return [];
	const response = await api.post("/playback/frames", {
		items: moments.map((moment) => ({
			mediaType: moment.mediaType,
			mediaId: moment.mediaId,
			at: Math.max(0, Math.floor(moment.at)),
		})),
	});
	return response.data?.frames ?? [];
}
