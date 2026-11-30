import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import { api } from "@/lib/api";
import MeshServeLimits, {
	automaticText,
	serveLimitsSummary,
} from "@/components/settings/mesh/MeshServeLimits";
import { renderWithClient } from "../renderWithClient";
import { makeGlobalState } from "./meshFixtures";

vi.mock("@/lib/api", () => ({ api: { get: vi.fn(), put: vi.fn() } }));
const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));
vi.mock("@/components/toast/ToastProvider", () => ({ useToast: () => toast }));

const put = vi.mocked(api.put);

beforeEach(() => {
	put.mockReset();
	put.mockResolvedValue({ data: {} });
	toast.error.mockReset();
});

function slider(label: string) {
	return screen.getByRole("slider", { name: label }) as HTMLInputElement;
}

const PEERS = "Strangers per torrent";
const TORRENTS = "Torrents served to strangers at once";
const UPLOAD = "Upload per torrent";

const MEASURE = {
	at: Math.floor(Date.now() / 1000),
	capacity_bps: 4_000_000,
	total_up_bps: 1_000_000,
	stranger_up_bps: 0,
	own_up_bps: 1_000_000,
	download_bps: 0,
	downloading: true,
	cpu_busy: null,
	disk_busy: null,
	budget_bps: 500_000,
	max_peers: 2,
	max_torrents: 1,
	upload_kib: 256,
	reasons: ["downloading" as const],
};

describe("MeshServeLimits custom caps", () => {
	test("each cap is a native range slider and there is no number box", () => {
		const { container } = renderWithClient(
			<MeshServeLimits state={makeGlobalState()} />,
		);
		for (const label of [PEERS, TORRENTS, UPLOAD])
			expect(slider(label).type).toBe("range");
		expect(container.querySelector('input[type="number"]')).toBeNull();
		expect(container.querySelector("select")).toBeNull();
	});

	test("the sliders start at the saved values", () => {
		renderWithClient(
			<MeshServeLimits
				state={makeGlobalState({ peers: 4, torrents: 3, upload: 512 })}
			/>,
		);
		expect(slider(PEERS).getAttribute("aria-valuetext")).toBe("4");
		expect(slider(TORRENTS).getAttribute("aria-valuetext")).toBe("3");
		expect(slider(UPLOAD).getAttribute("aria-valuetext")).toBe("512 KB/s");
	});

	test("null connection caps sit at the ceiling and a null upload rate is unlimited", () => {
		renderWithClient(
			<MeshServeLimits
				state={makeGlobalState({
					peers: null,
					torrents: null,
					upload: null,
				})}
			/>,
		);
		expect(slider(PEERS).value).toBe(slider(PEERS).max);
		expect(slider(PEERS).getAttribute("aria-valuetext")).toBe(
			"16, most allowed",
		);
		expect(slider(TORRENTS).getAttribute("aria-valuetext")).toBe(
			"20, most allowed",
		);
		expect(slider(UPLOAD).value).toBe(slider(UPLOAD).max);
		expect(slider(UPLOAD).getAttribute("aria-valuetext")).toBe("Unlimited");
	});

	test("Save stays off until a slider moves", () => {
		renderWithClient(<MeshServeLimits state={makeGlobalState()} />);
		const save = screen.getByRole("button", {
			name: "Save",
		}) as HTMLButtonElement;
		expect(save.disabled).toBe(true);
		fireEvent.change(slider(PEERS), { target: { value: "7" } });
		expect(save.disabled).toBe(false);
	});

	test("moving sliders saves custom caps with the values chosen", async () => {
		renderWithClient(<MeshServeLimits state={makeGlobalState()} />);
		// Slider positions are stop indexes. The body below names the value each stop stands for.
		fireEvent.change(slider(PEERS), { target: { value: "7" } });
		fireEvent.change(slider(UPLOAD), { target: { value: "6" } });
		expect(slider(UPLOAD).getAttribute("aria-valuetext")).toBe("1 MB/s");
		fireEvent.click(screen.getByRole("button", { name: "Save" }));
		await waitFor(() =>
			expect(put).toHaveBeenCalledWith("/mesh/global/serving", {
				mode: "custom",
				global_serve_max_peers: 8,
				global_serve_max_torrents: 3,
				global_serve_upload_kib: 1024,
			}),
		);
	});

	test("the last stops save null, the ceiling for connections and unlimited upload", async () => {
		renderWithClient(<MeshServeLimits state={makeGlobalState()} />);
		fireEvent.change(slider(TORRENTS), {
			target: { value: slider(TORRENTS).max },
		});
		fireEvent.change(slider(UPLOAD), {
			target: { value: slider(UPLOAD).max },
		});
		expect(slider(UPLOAD).getAttribute("aria-valuetext")).toBe("Unlimited");
		fireEvent.click(screen.getByRole("button", { name: "Save" }));
		await waitFor(() =>
			expect(put).toHaveBeenCalledWith("/mesh/global/serving", {
				mode: "custom",
				global_serve_max_peers: 4,
				global_serve_max_torrents: null,
				global_serve_upload_kib: null,
			}),
		);
	});

	test("a saved connection cap at its ceiling is sent as null", async () => {
		renderWithClient(
			<MeshServeLimits state={makeGlobalState({ peers: 16 })} />,
		);
		fireEvent.change(slider(UPLOAD), { target: { value: "0" } });
		fireEvent.click(screen.getByRole("button", { name: "Save" }));
		await waitFor(() =>
			expect(put).toHaveBeenCalledWith("/mesh/global/serving", {
				mode: "custom",
				global_serve_max_peers: null,
				global_serve_max_torrents: 3,
				global_serve_upload_kib: 16,
			}),
		);
	});

	test("choosing Automatic saves the automatic mode", async () => {
		renderWithClient(<MeshServeLimits state={makeGlobalState()} />);
		fireEvent.click(screen.getByRole("button", { name: "Automatic" }));
		await waitFor(() => expect(put).toHaveBeenCalledTimes(1));
		expect(put.mock.calls[0][1]).toMatchObject({ mode: "auto" });
	});

	test("choosing the mode already in use saves nothing", () => {
		renderWithClient(<MeshServeLimits state={makeGlobalState()} />);
		fireEvent.click(screen.getByRole("button", { name: "Custom" }));
		expect(put).not.toHaveBeenCalled();
	});

	test("a failed save shows an error with the server's reason", async () => {
		put.mockRejectedValue({ response: { data: { detail: "Too high" } } });
		renderWithClient(<MeshServeLimits state={makeGlobalState()} />);
		fireEvent.change(slider(PEERS), { target: { value: "1" } });
		fireEvent.click(screen.getByRole("button", { name: "Save" }));
		await waitFor(() =>
			expect(toast.error).toHaveBeenCalledWith(
				"Couldn't change the limits for strangers",
				{ description: "Too high" },
			),
		);
	});
});

describe("MeshServeLimits automatic mode", () => {
	test("shows no sliders and says it is measuring before a measurement", () => {
		renderWithClient(
			<MeshServeLimits state={makeGlobalState({ mode: "auto" })} />,
		);
		expect(screen.queryAllByRole("slider")).toHaveLength(0);
		expect(
			screen.getByText(
				"Measuring. Strangers get a small share until then.",
			),
		).toBeTruthy();
	});

	test("shows the measured caps and why they were held back", () => {
		renderWithClient(
			<MeshServeLimits
				state={makeGlobalState({ mode: "auto", measure: MEASURE })}
			/>,
		);
		expect(
			screen.getByText(
				"Up to 1 torrent(s), 2 stranger(s) each, at 256 KB/s per torrent.",
			),
		).toBeTruthy();
		expect(document.body.textContent).toContain(
			"held back by a download in progress",
		);
	});

	test("says no new strangers when the measurement allows no torrents", () => {
		expect(automaticText({ ...MEASURE, max_torrents: 0 })).toBe(
			"No new strangers right now.",
		);
	});
});

describe("serveLimitsSummary", () => {
	test("names custom caps, the ceiling and unlimited upload", () => {
		expect(
			serveLimitsSummary(
				makeGlobalState({ peers: null, torrents: 2, upload: null }),
			),
		).toBe(
			"Custom limits for strangers, 16, most allowed stranger(s) per torrent, 2 torrent(s), unlimited upload per torrent.",
		);
	});

	test("names a set upload rate", () => {
		expect(serveLimitsSummary(makeGlobalState({ upload: 2048 }))).toBe(
			"Custom limits for strangers, 4 stranger(s) per torrent, 3 torrent(s), 2 MB/s per torrent.",
		);
	});

	test("describes automatic limits", () => {
		expect(serveLimitsSummary(makeGlobalState({ mode: "auto" }))).toBe(
			"Limits for strangers are automatic. Measuring. Strangers get a small share until then.",
		);
	});
});
