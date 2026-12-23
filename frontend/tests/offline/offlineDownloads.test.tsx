import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import DeviceDownloadButton from "@/components/offline/DeviceDownloadButton";
import type { LocalDownload, QueuedProgress } from "@/lib/offline/db";
import { licenceTimes, needsRefresh, playRefusal } from "@/lib/offline/licence";
import {
	flushOfflineProgress,
	recordOfflineProgress,
	renewLicences,
	startDeviceDownload,
} from "@/lib/offline/manager";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => {
	const client = {
		get: vi.fn(),
		post: vi.fn(),
		put: vi.fn(),
		delete: vi.fn(),
	};
	return { default: client, api: client };
});

const granted = new Set<string>();
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({
		hasPermission: (permission: string) => granted.has(permission),
		loading: false,
	}),
}));

const toastSuccess = vi.fn();
vi.mock("@/components/toast/ToastProvider", () => ({
	useToast: () => ({ success: toastSuccess, error: vi.fn() }),
}));

vi.mock("@/lib/playback/capabilities", () => ({
	detectCapabilities: async () => ({ videoCodecs: ["h264"] }),
}));

// An in-memory stand-in for the IndexedDB records.
const records = new Map<number, LocalDownload>();
const progress = new Map<number, QueuedProgress>();
vi.mock("@/lib/offline/db", () => ({
	isOfflineStorageSupported: () => true,
	allDownloads: async () => [...records.values()],
	readDownload: async (id: number) => records.get(id) ?? null,
	writeDownload: async (download: LocalDownload) => {
		records.set(download.id, download);
	},
	updateDownload: async (
		id: number,
		change: (download: LocalDownload) => LocalDownload,
	) => {
		const current = records.get(id);
		if (!current) return null;
		const next = change(current);
		records.set(id, next);
		return next;
	},
	removeDownloadRecord: async (id: number) => {
		records.delete(id);
	},
	queueProgress: async (entry: QueuedProgress) => {
		progress.set(entry.downloadId, entry);
	},
	queuedProgress: async () => [...progress.values()],
	dropProgress: async (entry: QueuedProgress) => {
		if (progress.get(entry.downloadId)?.recordedAt === entry.recordedAt)
			progress.delete(entry.downloadId);
	},
}));

vi.mock("@/lib/offline/storage", () => ({
	deleteStoredFiles: vi.fn(async () => {}),
	isFileSystemSupported: () => true,
}));

const get = vi.mocked(api.get);
const post = vi.mocked(api.post);

function licence(claims: object): string {
	const body = btoa(JSON.stringify(claims))
		.replace(/\+/g, "-")
		.replace(/\//g, "_")
		.replace(/=+$/, "");
	return `${body}.signature`;
}

function now(): number {
	return Math.floor(Date.now() / 1000);
}

function stored(overrides: Partial<LocalDownload> = {}): LocalDownload {
	return {
		id: 1,
		sessionId: "s1",
		mediaType: "movie",
		mediaId: 7,
		quality: "720p",
		qualityLabel: "720p",
		title: "Feature",
		subtitle: null,
		posterUrl: null,
		duration: 100,
		contentType: "video/mp4",
		state: "stored",
		serverProgress: 1,
		totalBytes: 10,
		storedBytes: 10,
		chunkCount: 1,
		fileUrl: null,
		subtitles: [],
		licence: licence({ exp: now() + 3600, refreshAfter: now() + 60 }),
		refusal: null,
		error: null,
		createdAt: 1,
		storedAt: 2,
		...overrides,
	};
}

beforeEach(() => {
	get.mockReset();
	post.mockReset();
	records.clear();
	progress.clear();
	granted.clear();
	toastSuccess.mockReset();
	Object.defineProperty(navigator, "onLine", {
		configurable: true,
		get: () => true,
	});
});

describe("licences on the device", () => {
	test("read the expiry and the refresh time from the claims", () => {
		const times = licenceTimes(licence({ exp: 200, refreshAfter: 100 }));
		expect(times).toEqual({ expiresAt: 200, refreshAfter: 100 });
		expect(licenceTimes("not a licence")).toBeNull();
	});

	test("a stored download plays until its licence runs out or is refused", () => {
		expect(playRefusal(stored())).toBeNull();
		expect(
			playRefusal(stored({ licence: licence({ exp: now() - 1 }) })),
		).toEqual({ kind: "expired" });
		expect(playRefusal(stored({ refusal: "Signed out" }))).toEqual({
			kind: "refused",
			message: "Signed out",
		});
		expect(playRefusal(stored({ state: "downloading" }))).toEqual({
			kind: "notStored",
		});
	});

	test("a licence is renewed once its refresh time passed", () => {
		expect(needsRefresh(stored())).toBe(false);
		expect(
			needsRefresh(
				stored({
					licence: licence({
						exp: now() + 99,
						refreshAfter: now() - 1,
					}),
				}),
			),
		).toBe(true);
	});

	test("renewal stores new licences and stops refused downloads", async () => {
		records.set(1, stored());
		records.set(2, stored({ id: 2 }));
		post.mockResolvedValue({
			data: {
				results: [
					{ downloadId: 1, licence: "fresh.licence" },
					{
						downloadId: 2,
						refusal: "signedOut",
						message: "This device was signed out.",
					},
				],
			},
		});
		await renewLicences(true);
		expect(post).toHaveBeenCalledWith("/offline/licences", {
			licences: [stored().licence, stored({ id: 2 }).licence],
		});
		expect(records.get(1)?.licence).toBe("fresh.licence");
		expect(records.get(2)?.refusal).toBe("This device was signed out.");
		expect(playRefusal(records.get(2)!)).toEqual({
			kind: "refused",
			message: "This device was signed out.",
		});
	});

	test("signing in again brings a refused download back, a removed one stays refused", async () => {
		records.set(
			1,
			stored({ refusal: "Signed out", refusalReason: "signedOut" }),
		);
		records.set(
			2,
			stored({ id: 2, refusal: "Removed", refusalReason: "removed" }),
		);
		post.mockResolvedValue({
			data: { results: [{ downloadId: 1, licence: "fresh.licence" }] },
		});
		await renewLicences(true);
		expect(post).toHaveBeenCalledWith("/offline/licences", {
			licences: [stored().licence],
		});
		expect(records.get(1)?.refusal).toBeNull();
		expect(records.get(1)?.licence).toBe("fresh.licence");
		expect(records.get(2)?.refusal).toBe("Removed");
	});
});

describe("progress made offline", () => {
	test("is kept while offline and sent with its time once online", async () => {
		Object.defineProperty(navigator, "onLine", {
			configurable: true,
			get: () => false,
		});
		const download = stored();
		await recordOfflineProgress(download, 42, 100, false);
		await recordOfflineProgress(download, 50, 100, false);
		expect(progress.size).toBe(1);
		expect(post).not.toHaveBeenCalled();
		const entry = progress.get(1)!;
		expect(entry.position).toBe(50);

		post.mockResolvedValue({
			data: { results: [{ downloadId: 1, applied: true, reason: null }] },
		});
		await flushOfflineProgress();
		expect(post).toHaveBeenCalledWith("/offline/progress", {
			reports: [
				{
					licence: download.licence,
					position: 50,
					duration: 100,
					ended: false,
					recordedAt: entry.recordedAt,
				},
			],
		});
		expect(progress.size).toBe(0);
	});

	test("waits for the next sign-in when the device was signed out", async () => {
		const entry = (downloadId: number): QueuedProgress => ({
			downloadId,
			licence: `l${downloadId}`,
			position: 500,
			duration: 1000,
			ended: false,
			recordedAt: 10,
		});
		progress.set(1, entry(1));
		progress.set(2, entry(2));
		post.mockResolvedValue({
			data: {
				results: [
					{ downloadId: 1, applied: false, reason: "signedOut" },
					{ downloadId: 2, applied: false, reason: "older" },
				],
			},
		});
		await flushOfflineProgress();
		expect([...progress.keys()]).toEqual([1]);
	});

	test("stays queued when the server can't be reached", async () => {
		progress.set(1, {
			downloadId: 1,
			licence: "l",
			position: 5,
			duration: null,
			ended: false,
			recordedAt: 10,
		});
		post.mockRejectedValue(new Error("Network Error"));
		await expect(flushOfflineProgress()).rejects.toThrow();
		expect(progress.size).toBe(1);
	});
});

describe("starting a download", () => {
	test("keeps a record per item for the service worker to save", async () => {
		post.mockImplementation(async (url: string) => {
			if (url === "/offline/downloads")
				return {
					data: {
						downloads: [
							{
								id: 9,
								sessionId: "s1",
								mediaType: "episode",
								mediaId: 4,
								quality: "saver",
								qualityLabel: "Data saver",
								status: "queued",
								progress: 0,
								contentType: "video/mp4",
								media: {
									title: "Pilot",
									subtitle: "Show S1E1",
								},
							},
						],
						skipped: [],
					},
				};
			return { data: { results: [] } };
		});
		get.mockRejectedValue(new Error("offline"));
		await startDeviceDownload(
			{ kind: "season", showType: "show", showId: 3, seasonNumber: 1 },
			"saver",
		);
		expect(post).toHaveBeenCalledWith("/offline/downloads", {
			target: {
				kind: "season",
				showType: "show",
				showId: 3,
				seasonNumber: 1,
			},
			quality: "saver",
			capabilities: { videoCodecs: ["h264"] },
		});
		const record = records.get(9)!;
		expect(record.state).toBe("preparing");
		expect(record.title).toBe("Pilot");
		expect(record.chunkCount).toBe(0);
	});
});

describe("download button", () => {
	test("is hidden without the download permission", () => {
		granted.add("movies.play");
		renderWithClient(
			<DeviceDownloadButton
				target={{ kind: "item", mediaType: "movie", mediaId: 7 }}
				title="Feature"
			/>,
		);
		expect(screen.queryByText("Download to this device")).toBeNull();
	});

	test("offers the qualities the server lists and starts the download", async () => {
		granted.add("movies.play");
		granted.add("playback.download_device");
		post.mockImplementation(async (url: string) => {
			if (url === "/offline/options")
				return {
					data: {
						defaultQuality: "1080p",
						qualities: [
							{
								quality: "original",
								label: "Original",
								converted: false,
								available: false,
								reason: "This browser can't play HEVC video",
								height: null,
								estimatedBytes: 4e9,
							},
							{
								quality: "1080p",
								label: "1080p",
								converted: true,
								available: true,
								reason: null,
								height: 1080,
								estimatedBytes: 2e9,
							},
						],
					},
				};
			if (url === "/offline/downloads")
				return { data: { downloads: [], skipped: [] } };
			return { data: { results: [] } };
		});
		renderWithClient(
			<DeviceDownloadButton
				target={{ kind: "item", mediaType: "movie", mediaId: 7 }}
				title="Feature"
			/>,
		);
		fireEvent.click(screen.getByText("Download to this device"));
		await waitFor(() =>
			expect(screen.getByText(/Original is not offered/)).toBeTruthy(),
		);
		expect(screen.getByText(/1080p, about 1.86 GB/)).toBeTruthy();
		fireEvent.click(screen.getByRole("button", { name: "Download" }));
		await waitFor(() => expect(toastSuccess).toHaveBeenCalled());
		expect(post).toHaveBeenCalledWith(
			"/offline/downloads",
			expect.objectContaining({ quality: "1080p" }),
		);
	});
});
