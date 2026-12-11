import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import {
	downloadSubtitle,
	getSubtitleSyncStatus,
	listSubtitleFonts,
	saveSubtitleOffset,
	saveSubtitleStyle,
	searchSubtitles,
	startSubtitleSync,
} from "@/lib/api/subtitles";

vi.mock("@/lib/api", () => {
	const client = {
		get: vi.fn(),
		post: vi.fn(),
		put: vi.fn(),
		patch: vi.fn(),
	};
	return { default: client, api: client };
});

const get = vi.mocked(api.get);
const post = vi.mocked(api.post);
const put = vi.mocked(api.put);
const patch = vi.mocked(api.patch);
const media = { mediaType: "movie" as const, mediaId: 7 };

beforeEach(() => {
	get.mockReset();
	post.mockReset();
	put.mockReset();
	patch.mockReset();
});

afterEach(() => {
	vi.unstubAllGlobals();
});

describe("subtitles api", () => {
	test("search sends the item and language and fills missing fields", async () => {
		get.mockResolvedValueOnce({
			data: [
				{
					id: "os-1",
					provider: "opensubtitles",
					language: "en",
					releaseName: "Movie.2024.1080p",
					hearingImpaired: true,
					forced: false,
					score: 92,
					matchesRelease: true,
				},
				{ id: 5, provider: "podnapisi" },
			],
		});
		const results = await searchSubtitles(media, "en");
		expect(get).toHaveBeenCalledWith("/subtitles/search", {
			params: { mediaType: "movie", mediaId: 7, language: "en" },
		});
		expect(results[0]).toMatchObject({
			id: "os-1",
			hearingImpaired: true,
			matchesRelease: true,
			score: 92,
		});
		expect(results[1]).toEqual({
			id: "5",
			provider: "podnapisi",
			language: null,
			releaseName: null,
			hearingImpaired: false,
			forced: false,
			score: null,
			matchesRelease: false,
		});
	});

	test("download, sync and offset carry the live playback session", async () => {
		const live = { ...media, fileId: 4, playSessionId: "live-1" };
		post.mockResolvedValueOnce({ data: { index: 40, url: "/s.vtt" } });
		expect(await downloadSubtitle(live, "os-1")).toEqual({
			index: 40,
			url: "/s.vtt",
		});
		expect(post).toHaveBeenLastCalledWith("/subtitles/download", {
			mediaType: "movie",
			mediaId: 7,
			playSessionId: "live-1",
			resultId: "os-1",
		});

		post.mockResolvedValueOnce({
			data: { taskId: "abc", status: "queued" },
		});
		await startSubtitleSync(live, 3);
		expect(post).toHaveBeenLastCalledWith("/subtitles/sync", {
			mediaType: "movie",
			mediaId: 7,
			fileId: 4,
			playSessionId: "live-1",
			track: 3,
		});

		put.mockResolvedValueOnce({
			data: {
				fileId: 4,
				track: 3,
				trackKey: "sidecar:a1",
				offsetMs: 900,
			},
		});
		expect(await saveSubtitleOffset(live, 3, 950)).toEqual({
			fileId: 4,
			track: 3,
			trackKey: "sidecar:a1",
			offsetMs: 900,
		});
		expect(put).toHaveBeenLastCalledWith("/subtitles/offset", {
			mediaType: "movie",
			mediaId: 7,
			fileId: 4,
			playSessionId: "live-1",
			track: 3,
			offsetMs: 950,
		});

		put.mockResolvedValueOnce({});
		expect(
			await saveSubtitleOffset({ ...media, playSessionId: null }, 5, 0),
		).toEqual({ fileId: null, track: 5, trackKey: null, offsetMs: 0 });
		expect(put).toHaveBeenLastCalledWith("/subtitles/offset", {
			mediaType: "movie",
			mediaId: 7,
			track: 5,
			offsetMs: 0,
		});
	});

	test("download, sync, offset and style calls use the contract bodies", async () => {
		post.mockResolvedValueOnce({ data: { index: 12, url: "/s.vtt" } });
		expect(await downloadSubtitle(media, "os-1")).toEqual({
			index: 12,
			url: "/s.vtt",
		});
		expect(post).toHaveBeenLastCalledWith("/subtitles/download", {
			mediaType: "movie",
			mediaId: 7,
			resultId: "os-1",
		});

		post.mockResolvedValueOnce({
			data: { taskId: "abc", status: "queued" },
		});
		expect(await startSubtitleSync(media, 3)).toMatchObject({
			taskId: "abc",
			state: "running",
		});
		expect(post).toHaveBeenLastCalledWith("/subtitles/sync", {
			mediaType: "movie",
			mediaId: 7,
			track: 3,
		});

		get.mockResolvedValueOnce({
			data: { status: "running", progress: 55 },
		});
		expect(await getSubtitleSyncStatus("abc")).toMatchObject({
			taskId: "abc",
			progress: 0.55,
		});
		expect(get).toHaveBeenLastCalledWith("/subtitles/sync/abc");

		put.mockResolvedValueOnce({
			data: {
				fileId: 4,
				track: 3,
				trackKey: "embedded:3",
				offsetMs: -250,
			},
		});
		expect(
			await saveSubtitleOffset({ ...media, fileId: 4 }, 3, -250),
		).toEqual({
			fileId: 4,
			track: 3,
			trackKey: "embedded:3",
			offsetMs: -250,
		});
		expect(put).toHaveBeenCalledWith("/subtitles/offset", {
			mediaType: "movie",
			mediaId: 7,
			fileId: 4,
			track: 3,
			offsetMs: -250,
		});

		patch.mockResolvedValueOnce({});
		const style = {
			size: "large" as const,
			color: "#ffff00",
			background: "box" as const,
			position: "raised" as const,
		};
		await saveSubtitleStyle(2, style);
		expect(patch).toHaveBeenCalledWith("/profiles/2", {
			subtitleStyle: style,
		});
	});

	test("font lists resolve to absolute links and ignore bad entries", async () => {
		const fetchMock = vi.fn(async () => ({
			ok: true,
			json: async () => [
				{
					name: "Gandhi.ttf",
					mimetype: "font/ttf",
					url: "/stream/s1/fonts/0?t=x",
				},
				{ name: "broken" },
			],
		}));
		vi.stubGlobal("fetch", fetchMock);
		const fonts = await listSubtitleFonts("/stream/s1/fonts?t=x");
		expect(fetchMock).toHaveBeenCalledWith(
			`${window.location.origin}/stream/s1/fonts?t=x`,
		);
		expect(fonts).toEqual([
			{
				name: "Gandhi.ttf",
				mimetype: "font/ttf",
				url: `${window.location.origin}/stream/s1/fonts/0?t=x`,
			},
		]);
	});
});
