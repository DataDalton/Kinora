import api from "../api";

// Screenshots taken from the original file of a playing title, at full resolution.

export interface Screenshot {
	id: number;
	mediaType: string;
	mediaId: number;
	title: string;
	// Seconds into the title.
	position: number;
	width: number;
	height: number;
	withSubtitles: boolean;
	createdAt: string;
	imageUrl: string;
}

export interface ScreenshotPage {
	items: Screenshot[];
	total: number;
}

export const SCREENSHOTS_QUERY_KEY = "screenshots";
export const SCREENSHOT_PAGE_SIZE = 24;

type Raw = Record<string, unknown>;

export function normalizeScreenshot(raw: Raw): Screenshot {
	return {
		id: Number(raw.id),
		mediaType: String(raw.mediaType ?? ""),
		mediaId: Number(raw.mediaId ?? 0),
		title: String(raw.title ?? ""),
		position: Number(raw.position ?? 0),
		width: Number(raw.width ?? 0),
		height: Number(raw.height ?? 0),
		withSubtitles: raw.withSubtitles === true,
		createdAt: String(raw.createdAt ?? ""),
		imageUrl: String(raw.imageUrl ?? `/screenshots/${raw.id}/image`),
	};
}

// Takes the frame at the position from the session's original file. Subtitles are drawn in
// when asked, from the subtitle stream subtitleIndex names, the one showing in the player.
export async function takeScreenshot(
	playSessionId: string,
	position: number,
	subtitles: boolean,
	subtitleIndex: number | null = null,
): Promise<Screenshot> {
	const response = await api.post(
		`/playback/sessions/${playSessionId}/screenshot`,
		subtitles && subtitleIndex !== null
			? { position, subtitles, subtitleIndex }
			: { position, subtitles },
	);
	return normalizeScreenshot(response.data ?? {});
}

// One page of the user's screenshots, newest first. The server answers with the page and
// whether more follow, so the total counts one more page while there are.
export async function listScreenshots(
	page: number,
	pageSize = SCREENSHOT_PAGE_SIZE,
): Promise<ScreenshotPage> {
	const offset = (page - 1) * pageSize;
	const response = await api.get("/screenshots", {
		params: { offset, limit: pageSize },
	});
	const data = response.data;
	const rows: Raw[] = Array.isArray(data)
		? data
		: Array.isArray(data?.screenshots)
			? data.screenshots
			: Array.isArray(data?.items)
				? data.items
				: [];
	const items = rows.map(normalizeScreenshot);
	const total =
		typeof data?.total === "number"
			? data.total
			: data?.more === true
				? offset + pageSize + 1
				: offset + items.length;
	return { items, total };
}

// The server's image link carries its own token and starts at the API root, so it is moved
// onto the API base the page talks to, which can be another host in development.
const API_ROOT = "/api/v1/";

export function screenshotImageUrl(shot: Screenshot): string {
	const base = api.defaults?.baseURL;
	if (!base || !shot.imageUrl.startsWith(API_ROOT)) return shot.imageUrl;
	return `${base.replace(/\/+$/, "")}/${shot.imageUrl.slice(API_ROOT.length)}`;
}

export async function deleteScreenshot(id: number): Promise<void> {
	await api.delete(`/screenshots/${id}`);
}

// The image bytes, read with the signed-in session so it works whether or not the image
// link carries its own token.
export async function fetchScreenshotImage(id: number): Promise<Blob> {
	const response = await api.get(`/screenshots/${id}/image`, {
		responseType: "blob",
	});
	return response.data as Blob;
}

// A file name such as "Movie title 01-02-03.jpg" for a screenshot.
export function screenshotFileName(shot: Screenshot, type?: string): string {
	const total = Math.max(0, Math.floor(shot.position));
	const parts = [
		Math.floor(total / 3600),
		Math.floor((total % 3600) / 60),
		total % 60,
	].map((part) => String(part).padStart(2, "0"));
	const extension = type?.includes("png")
		? "png"
		: type?.includes("webp")
			? "webp"
			: "jpg";
	const title =
		shot.title
			.replace(/[\\/:*?"<>|]+/g, " ")
			.replace(/\s+/g, " ")
			.trim() || "Screenshot";
	return `${title} ${parts.join("-")}.${extension}`;
}

// Saves a screenshot's image to the device.
export async function downloadScreenshot(shot: Screenshot): Promise<void> {
	const blob = await fetchScreenshotImage(shot.id);
	const url = URL.createObjectURL(blob);
	try {
		const link = document.createElement("a");
		link.href = url;
		link.download = screenshotFileName(shot, blob.type);
		document.body.appendChild(link);
		link.click();
		link.remove();
	} finally {
		window.setTimeout(() => URL.revokeObjectURL(url), 0);
	}
}
