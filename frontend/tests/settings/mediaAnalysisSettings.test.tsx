import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import { api } from "@/lib/api";
import MediaAnalysisSettings from "@/components/MediaAnalysisSettings";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => ({
	api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
}));

const get = vi.mocked(api.get);
const post = vi.mocked(api.post);
const put = vi.mocked(api.put);

const STATUS = {
	enabled: true,
	background: {
		summary: "Running 3 at once, server idle",
		paused: false,
		slots: 4,
		running: 3,
		watching: 0,
	},
	analysisWaiting: 12,
	thumbnailsWaiting: 4,
	analyzedFiles: 300,
	failedFiles: 2,
	lastAnalyzedAt: "2026-12-02T03:00:00Z",
	lastRun: {
		timestamp: "2026-12-02T03:10:00Z",
		status: "success",
		durationMs: 95_000,
	},
};

beforeEach(() => {
	get.mockReset();
	post.mockReset();
	put.mockReset();
	get.mockResolvedValue({ data: STATUS });
	post.mockResolvedValue({ data: { queued: true } });
	put.mockResolvedValue({ data: {} });
});

describe("media analysis settings", () => {
	test("shows the switch, the live state and the backlog with no hour pickers", async () => {
		renderWithClient(<MediaAnalysisSettings canSave />);
		expect(await screen.findByText("12")).toBeTruthy();
		expect(screen.getByText("4")).toBeTruthy();
		expect(screen.getByText("300, 2 failed")).toBeTruthy();
		expect(screen.getByText(/took 1m 35s/)).toBeTruthy();
		expect(screen.getByText("Running 3 at once, server idle")).toBeTruthy();
		const toggle = screen.getByRole("switch", {
			name: /Analyze automatically/,
		});
		expect(toggle.getAttribute("aria-checked")).toBe("true");
		expect(screen.queryByRole("button", { name: "Start hour" })).toBeNull();
		expect(screen.queryByText(/hours/i)).toBeNull();
		expect(get).toHaveBeenCalledWith("/media-analysis/status");
	});

	test("the switch saves at once and Run now starts a pass", async () => {
		renderWithClient(<MediaAnalysisSettings canSave />);
		fireEvent.click(
			await screen.findByRole("switch", {
				name: /Analyze automatically/,
			}),
		);
		await waitFor(() =>
			expect(put).toHaveBeenCalledWith(
				"/settings/media_analysis_enabled",
				{ value: "false" },
			),
		);
		fireEvent.click(screen.getByRole("button", { name: "Run now" }));
		await waitFor(() =>
			expect(post).toHaveBeenCalledWith("/media-analysis/run"),
		);
		expect(await screen.findByText("Started")).toBeTruthy();
	});

	test("a paused server and a switched off analysis read plainly", async () => {
		get.mockResolvedValue({
			data: {
				...STATUS,
				background: {
					...STATUS.background,
					summary: "Paused while 2 people are watching",
					paused: true,
					running: 0,
					slots: 0,
					watching: 2,
				},
			},
		});
		renderWithClient(<MediaAnalysisSettings canSave />);
		expect(
			await screen.findByText("Paused while 2 people are watching"),
		).toBeTruthy();

		get.mockResolvedValue({ data: { ...STATUS, enabled: false } });
		renderWithClient(<MediaAnalysisSettings canSave />);
		expect(
			await screen.findByText(/Automatic analysis is off/),
		).toBeTruthy();
	});

	test("viewers without access see nothing and others cannot switch it", async () => {
		get.mockRejectedValueOnce(new Error("forbidden"));
		const { container } = renderWithClient(
			<MediaAnalysisSettings canSave />,
		);
		await waitFor(() => expect(get).toHaveBeenCalled());
		await waitFor(() => expect(container.textContent).toBe(""));

		get.mockResolvedValue({ data: STATUS });
		renderWithClient(<MediaAnalysisSettings canSave={false} />);
		expect(await screen.findByText("12")).toBeTruthy();
		expect(
			(
				screen.getByRole("switch", {
					name: /Analyze automatically/,
				}) as HTMLButtonElement
			).disabled,
		).toBe(true);
	});
});
