import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import { api } from "@/lib/api";
import {
	StreamingSection,
	WatchPartiesSection,
} from "@/components/settings/PlaybackSections";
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
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({ hasPermission: () => true }),
}));

const RUN = {
	runId: "run-1",
	target: "stream",
	startedAt: "2026-12-01T10:00:00+00:00",
	finishedAt: "2026-12-01T10:05:00+00:00",
	ffmpegVersion: "n9.1-test",
	cpu: { model: "Test CPU", threads: 24 },
	gpu: "Test GPU",
	realtimeNeeded: 1.1,
	status: "done",
	tests: [
		{
			group: "video",
			name: "H.264 1080p",
			detail: "4K HEVC to 1080p",
			encoder: "h264_nvenc",
			seconds: 10,
			wallSeconds: 1,
			fps: 240,
			realtime: 10,
			error: null,
		},
	],
	capacity: [
		{
			kind: "video1080",
			label: "1080p H.264 from HEVC",
			streams: 17,
			atLeast: false,
			encoder: "h264_nvenc",
			trials: [
				{
					streams: 17,
					minSpeed: 1.2,
					totalSpeed: 21,
					gpuEncodes: 12,
					error: null,
				},
			],
		},
	],
};

const get = vi.mocked(api.get);
const post = vi.mocked(api.post);

beforeEach(() => {
	get.mockReset();
	post.mockReset();
	post.mockResolvedValue({ data: {} });
	get.mockImplementation(async (url: string) => {
		if (url === "/transcoding/benchmarks")
			return {
				data: {
					active: [],
					history: [RUN],
					limit: {
						setting: "auto",
						automatic: true,
						streams: 17,
						weights: { video: 1, hdr: 2.5 },
						benchmarkRunId: "run-1",
						measuredAt: RUN.finishedAt,
					},
				},
			};
		if (url === "/settings/playback_max_conversions")
			return { data: { value: "auto" } };
		if (url === "/compute-pool/night-prep")
			throw new Error("no night prep in this test");
		if (url === "/parties")
			return {
				data: {
					canHost: true,
					parties: [
						{
							id: "party-1",
							title: "Movie Night",
							hostName: "sam",
							isHost: false,
							watching: 3,
							expiresAt: null,
							locked: false,
							hasPin: true,
							invited: true,
							joined: false,
							mediaType: "movie",
							mediaId: 5,
						},
					],
				},
			};
		return { data: [] };
	});
});

describe("Streaming settings", () => {
	test("the conversion limit, upload for viewers away and benchmarks share one section", async () => {
		renderWithClient(<StreamingSection />);
		expect(
			await screen.findByText("Conversions while playing"),
		).toBeTruthy();
		expect(
			await screen.findByText("Upload for viewers away from home"),
		).toBeTruthy();
		expect(await screen.findByText("Benchmarks")).toBeTruthy();
	});

	test("automatic is chosen and explained from the newest benchmark", async () => {
		renderWithClient(<StreamingSection />);
		expect(
			(
				await screen.findByRole("button", {
					name: "Conversion limit mode",
				})
			).textContent,
		).toContain("Automatic");
		expect(
			await screen.findByText(/allows 17 conversions at once/),
		).toBeTruthy();
		expect(screen.queryByLabelText("Conversions while playing")).toBeNull();
	});

	test("benchmark results show viewers, tests and history, and a run starts", async () => {
		renderWithClient(<StreamingSection />);
		expect(await screen.findByText("1080p H.264 from HEVC")).toBeTruthy();
		expect(screen.getByText("17")).toBeTruthy();
		expect(screen.getByText("10x")).toBeTruthy();
		expect(
			screen.getByText(/ffmpeg n9.1-test\. Test GPU with Test CPU/),
		).toBeTruthy();
		fireEvent.click(screen.getByRole("button", { name: /Run benchmark/ }));
		await waitFor(() =>
			expect(post).toHaveBeenCalledWith("/transcoding/benchmarks", {
				targets: ["stream", "transcode"],
			}),
		);
	});
});

describe("Watch Parties settings", () => {
	test("lists the running parties with a join link", async () => {
		renderWithClient(<WatchPartiesSection />);
		expect(await screen.findByText("Movie Night")).toBeTruthy();
		expect(screen.getByText("Invited")).toBeTruthy();
		expect(
			screen.getByRole("link", { name: /Join/ }).getAttribute("href"),
		).toBe("/play/movie/5?party=party-1");
	});
});
