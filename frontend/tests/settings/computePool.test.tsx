import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import { api } from "@/lib/api";
import ComputePoolPanel, { workerState } from "@/components/ComputePoolPanel";
import NightPrepSettings, {
	draftChanges,
	draftFrom,
} from "@/components/NightPrepSettings";
import {
	serverAddress,
	workerCommands,
	type NightPrepStatus,
	type PoolOverview,
	type PoolWorker,
} from "@/lib/api/computePool";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => ({
	api: {
		get: vi.fn(),
		post: vi.fn(),
		put: vi.fn(),
		patch: vi.fn(),
		delete: vi.fn(),
	},
}));

const WORKER: PoolWorker = {
	id: 4,
	name: "Gaming PC",
	enabled: true,
	online: true,
	available: true,
	idle: true,
	takesBackground: true,
	benchmarking: false,
	address: "192.168.1.20",
	version: "1",
	pairedAt: "2026-12-09T20:00:00Z",
	lastSeenAt: "2026-12-09T21:00:00Z",
	hardware: "NVIDIA GPU",
	encoders: ["h264_nvenc", "libx264"],
	cpu: "Ryzen 9",
	gpu: "GeForce RTX 4090",
	cpuCount: 32,
	benchmark: "GPU H.264 900 fps, CPU H.264 180 fps",
	benchmarkError: null,
	benchmarkedAt: "2026-12-09T20:01:00Z",
	jobs: [
		{
			jobId: "j1",
			kind: "live",
			kindLabel: "Live conversion",
			label: "movie 12",
			startedAt: Date.now() / 1000 - 120,
		},
	],
};

const BACKGROUND = {
	summary: "Running 2 at once with 1 other machine, server idle",
	paused: false,
	slots: 2,
	running: 2,
	watching: 0,
};

const OVERVIEW: PoolOverview = {
	relayOnline: true,
	background: BACKGROUND,
	linkPort: 8790,
	server: {
		hardware: "CPU only",
		encoders: ["libx264"],
		load: 1,
		benchmarking: false,
		cpu: "Intel N100",
		gpu: null,
		cpuCount: 4,
		benchmark: "CPU H.264 40 fps, analysis 300 fps",
		benchmarkError: null,
		benchmarkedAt: "2026-12-09T19:00:00Z",
	},
	workers: [WORKER],
};

const NIGHT: NightPrepStatus = {
	enabled: false,
	maxBytes: 50 * 1024 ** 3,
	background: BACKGROUND,
	ready: 2,
	failed: 0,
	usedBytes: 6 * 1024 ** 3,
	played: 1,
	measured: 40,
	copies: [
		{
			fileId: 3,
			fileName: "Big Movie.mkv",
			status: "ready",
			sizeBytes: 3 * 1024 ** 3,
			height: 1080,
			videoBitrate: 6_000_000,
			machine: "Gaming PC",
			error: null,
			seconds: 600,
			createdAt: "2026-12-09T03:00:00Z",
			lastUsedAt: null,
		},
	],
	inProgress: [],
	lastRun: null,
};

const get = vi.mocked(api.get);
const post = vi.mocked(api.post);
const put = vi.mocked(api.put);
const patch = vi.mocked(api.patch);
const remove = vi.mocked(api.delete);

beforeEach(() => {
	for (const mock of [get, post, put, patch, remove]) mock.mockReset();
	get.mockImplementation(async (url: string) =>
		url === "/compute-pool/night-prep"
			? { data: NIGHT }
			: { data: OVERVIEW },
	);
	post.mockImplementation(async (url: string) =>
		url === "/compute-pool/pairing-code"
			? {
					data: {
						code: "ABCDE-FGHJK",
						expiresAt: "2026-12-09T22:15:00Z",
						linkPort: 8790,
					},
				}
			: { data: {} },
	);
	patch.mockResolvedValue({ data: WORKER });
	put.mockResolvedValue({ data: NIGHT });
	remove.mockResolvedValue({ data: {} });
});

describe("compute pool helpers", () => {
	test("machine states read plainly", () => {
		expect(workerState(WORKER)).toBe("Working");
		expect(workerState({ ...WORKER, online: false })).toBe("Offline");
		expect(workerState({ ...WORKER, jobs: [] })).toBe("Online, ready");
		expect(
			workerState({
				...WORKER,
				jobs: [],
				idle: false,
				takesBackground: false,
			}),
		).toBe("Online, in use, so it takes live conversions only");
		expect(workerState({ ...WORKER, enabled: false })).toBe(
			"Online, turned off",
		);
	});

	test("the pairing commands name the server, the code and the GPU add-on", () => {
		expect(serverAddress("kinora.lan", 8790)).toBe("kinora.lan");
		expect(serverAddress("fd00::5", 9000)).toBe("[fd00::5]:9000");
		expect(serverAddress("[fd00::5]", 9000)).toBe("[fd00::5]:9000");
		expect(serverAddress("[fd00::5]", 8790)).toBe("[fd00::5]");
		expect(workerCommands("10.0.0.2", "ABCDE-FGHJK", "nvidia")).toEqual([
			"docker compose -f docker-compose.worker.yml -f docker-compose.worker.gpu-nvidia.yml run --rm worker pair 10.0.0.2 ABCDE-FGHJK",
			"docker compose -f docker-compose.worker.yml -f docker-compose.worker.gpu-nvidia.yml up -d",
		]);
		expect(workerCommands("10.0.0.2", "X", "none")[1]).toBe(
			"docker compose -f docker-compose.worker.yml up -d",
		);
	});

	test("prepared copies save only what changed", () => {
		const draft = draftFrom(NIGHT);
		expect(draft).toEqual({ enabled: false, maxGb: "50" });
		expect(draftChanges(draft, NIGHT)).toBeNull();
		expect(
			draftChanges({ ...draft, enabled: true, maxGb: "80" }, NIGHT),
		).toEqual({
			enabled: true,
			maxGb: 80,
		});
		expect(draftChanges({ ...draft, maxGb: "0" }, NIGHT)).toBeNull();
	});
});

describe("compute pool section", () => {
	test("lists the server and the machines with their jobs and speed", async () => {
		renderWithClient(<ComputePoolPanel canEdit />);
		expect(await screen.findByText("Gaming PC")).toBeTruthy();
		expect(screen.getByText("GeForce RTX 4090")).toBeTruthy();
		expect(screen.getByText(/GPU H.264 900 fps/)).toBeTruthy();
		expect(
			screen.getByText(/Live conversion, movie 12, for 2 min/),
		).toBeTruthy();
		expect(
			screen.getByText("Converting 1 stream for viewers"),
		).toBeTruthy();
		expect(screen.getByText(/Working, 192.168.1.20/)).toBeTruthy();
		expect(screen.getByText(BACKGROUND.summary)).toBeTruthy();
		expect(screen.queryByText(/hours/i)).toBeNull();
	});

	test("the switch and removal change the machine", async () => {
		renderWithClient(<ComputePoolPanel canEdit />);
		fireEvent.click(
			await screen.findByRole("switch", { name: "Use Gaming PC" }),
		);
		await waitFor(() =>
			expect(patch).toHaveBeenCalledWith("/compute-pool/workers/4", {
				enabled: false,
			}),
		);
		expect(
			screen.queryByRole("button", { name: "When Gaming PC takes work" }),
		).toBeNull();
		fireEvent.click(screen.getByRole("button", { name: "Remove" }));
		const dialog = await screen.findByRole("dialog", {
			name: "Remove machine",
		});
		fireEvent.click(within(dialog).getByRole("button", { name: "Remove" }));
		await waitFor(() =>
			expect(remove).toHaveBeenCalledWith("/compute-pool/workers/4"),
		);
	});

	test("adding a machine shows its code and commands and closes on Escape", async () => {
		renderWithClient(<ComputePoolPanel canEdit />);
		fireEvent.click(
			await screen.findByRole("button", { name: "Add machine" }),
		);
		const dialog = await screen.findByRole("dialog", {
			name: "Add a machine",
		});
		expect(within(dialog).getByText("ABCDE-FGHJK")).toBeTruthy();
		expect(
			within(dialog).getByText(
				`docker compose -f docker-compose.worker.yml run --rm worker pair ${window.location.hostname} ABCDE-FGHJK`,
			),
		).toBeTruthy();
		fireEvent.keyDown(document, { key: "Escape" });
		await waitFor(() =>
			expect(
				screen.queryByRole("dialog", { name: "Add a machine" }),
			).toBeNull(),
		);
	});

	test("without the admin permission nothing can be changed", async () => {
		renderWithClient(<ComputePoolPanel canEdit={false} />);
		expect(await screen.findByText("Gaming PC")).toBeTruthy();
		expect(
			screen.queryByRole("button", { name: "Add machine" }),
		).toBeNull();
		expect(screen.queryByRole("button", { name: "Remove" })).toBeNull();
	});

	test("prepared copies are left to the Streaming settings", async () => {
		renderWithClient(<ComputePoolPanel canEdit />);
		expect(await screen.findByText("Gaming PC")).toBeTruthy();
		expect(screen.queryByText("Prepared copies")).toBeNull();
	});
});

describe("prepared copies", () => {
	test("prepared copies turn on with a disk cap and show the live state", async () => {
		renderWithClient(<NightPrepSettings canEdit />);
		expect(
			await screen.findByText(
				/Big Movie.mkv, 3 GB, 1080p, made on Gaming PC/,
			),
		).toBeTruthy();
		expect(screen.getByText("Prepared copies are off.")).toBeTruthy();
		expect(screen.queryByText(/hours/i)).toBeNull();
		fireEvent.click(
			screen.getByRole("switch", {
				name: /Prepare copies automatically/,
			}),
		);
		fireEvent.change(screen.getByLabelText("Disk space for copies in GB"), {
			target: { value: "100" },
		});
		fireEvent.click(screen.getByRole("button", { name: "Save" }));
		await waitFor(() =>
			expect(put).toHaveBeenCalledWith("/compute-pool/night-prep", {
				enabled: true,
				maxGb: 100,
			}),
		);
	});

	test("while on, the card shows what the server runs now", async () => {
		get.mockImplementation(async () => ({
			data: {
				...NIGHT,
				enabled: true,
				background: {
					...BACKGROUND,
					summary: "Paused while 1 person is watching",
					paused: true,
				},
			},
		}));
		renderWithClient(<NightPrepSettings canEdit />);
		expect(
			await screen.findByText("Paused while 1 person is watching"),
		).toBeTruthy();
	});
});
