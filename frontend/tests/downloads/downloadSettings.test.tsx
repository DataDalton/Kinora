import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import DownloadSettingsPage from "@/app/downloads/settings/page";
import type { AutomationSettings } from "@/types/downloads";
import type { DownloadSettings } from "@/types/downloads";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => {
	const client = {
		get: vi.fn(),
		put: vi.fn(),
		post: vi.fn(),
		delete: vi.fn(),
	};
	return { default: client, api: client };
});
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({ hasPermission: () => true }),
}));
vi.mock("@/components/toast/ToastProvider", () => ({
	useToast: () => ({ success: vi.fn(), error: vi.fn() }),
}));

// Values no frontend constant holds, so any of them on screen or in a request came from the API.
const AUTOMATION: AutomationSettings = {
	active_peer_pause_enabled: false,
	active_peer_pause_minutes: 30,
	rare_seed_preserve_enabled: true,
	rare_seed_threshold: 7,
	offpeak_enabled: false,
	offpeak_start_hour: 0,
	offpeak_end_hour: 8,
	offpeak_action: "alt_speed",
	offpeak_days: [],
	disk_pause_enabled: true,
	disk_min_free_unit: "gb",
	disk_min_free_gb: 40,
	auto_recovery_enabled: false,
	stall_timeout_minutes: 60,
	seed_then_cleanup_enabled: false,
	gluetun_enabled: false,
	gluetun_url: "http://vpn-from-api:9000",
	vpn_kill_switch_enabled: true,
	vpn_port_sync_enabled: true,
	vpn_forwarded_port: null,
	mesh_forwarded_port: null,
	dl_limit_kbps: 0,
	up_limit_kbps: 0,
	alt_dl_limit_kbps: 0,
	alt_up_limit_kbps: 0,
};

const SETTINGS: DownloadSettings = {
	configured: true,
	seed_ratio_limit: null,
	seed_time_limit: null,
	inactive_seed_time_limit: null,
	seed_action: "pause",
	allow_profile_seed_override: true,
	gluetun_api_key_set: false,
	automation: AUTOMATION,
	automation_limits: {
		fields: { rare_seed_threshold: { min: 2, max: 17 } },
		disk_min_free_by_unit: {
			gb: { min: 15, max: 345, step: 15, default: 45 },
			percent: { min: 3, max: 33, step: 1, default: 13 },
		},
	},
	indexer_rule_defaults: {
		min_ratio: 2.5,
		min_seed_minutes: 999,
		enabled: true,
	},
};

const get = vi.mocked(api.get);
const put = vi.mocked(api.put);

beforeEach(() => {
	get.mockReset();
	put.mockReset();
	get.mockImplementation(async (url: string) => {
		if (url === "/downloads/settings") return { data: SETTINGS };
		if (url === "/downloads/indexer-rules") return { data: [] };
		throw new Error(`unexpected request ${url}`);
	});
	put.mockResolvedValue({ data: {} });
});

function sliders() {
	return screen
		.getAllByRole("slider")
		.filter((el) => el.tagName === "INPUT") as HTMLInputElement[];
}

describe("download settings page", () => {
	test("the rare seed slider uses the range the API serves", async () => {
		renderWithClient(<DownloadSettingsPage />);
		fireEvent.click(await screen.findByText("Smart rules"));
		const [rareSeed] = sliders();
		expect(rareSeed.min).toBe("2");
		expect(rareSeed.max).toBe("17");
	});

	test("the free space slider and unit default come from the API", async () => {
		renderWithClient(<DownloadSettingsPage />);
		fireEvent.click(await screen.findByText("Reliability"));
		let [disk] = sliders();
		expect([disk.min, disk.max, disk.step]).toEqual(["15", "345", "15"]);

		fireEvent.click(screen.getByText("Percent"));
		[disk] = sliders();
		expect([disk.min, disk.max]).toEqual(["3", "33"]);
		expect(disk.value).toBe("13");
	});

	test("a typed free space value is held inside the accepted range", async () => {
		renderWithClient(<DownloadSettingsPage />);
		fireEvent.click(await screen.findByText("Reliability"));
		const typed = screen
			.getAllByDisplayValue("40")
			.find((el) => (el as HTMLInputElement).type === "text")!;
		fireEvent.change(typed, { target: { value: "9000" } });
		expect((typed as HTMLInputElement).value).toBe("345");
	});

	test("a new indexer rule starts from the defaults the API serves", async () => {
		renderWithClient(<DownloadSettingsPage />);
		fireEvent.click(await screen.findByText("Indexer rules"));
		fireEvent.click(screen.getByText("Add rule"));
		fireEvent.change(screen.getByPlaceholderText("e.g. Rutracker"), {
			target: { value: "Tracker" },
		});
		fireEvent.click(screen.getByText("Save rule"));
		await waitFor(() =>
			expect(put).toHaveBeenCalledWith("/downloads/indexer-rules", {
				indexer: "Tracker",
				min_ratio: 2.5,
				min_seed_minutes: 999,
				enabled: true,
			}),
		);
	});

	test("a save puts the saved values in the cache the form is filled from", async () => {
		// The server answers later reads with what was last saved.
		let saved: Partial<DownloadSettings> = {};
		put.mockImplementation(async (url: string, body: unknown) => {
			if (url === "/downloads/settings") {
				saved = body as Partial<DownloadSettings>;
			}
			return { data: { success: true } };
		});
		get.mockImplementation(async (url: string) => {
			if (url === "/downloads/settings")
				return { data: { ...SETTINGS, ...saved } };
			if (url === "/downloads/indexer-rules") return { data: [] };
			throw new Error(`unexpected request ${url}`);
		});
		const { queryClient, unmount } = renderWithClient(
			<DownloadSettingsPage />,
		);
		const [setRatio] = await screen.findAllByText("Set a limit");
		fireEvent.click(setRatio);
		fireEvent.click(screen.getByText("Save"));
		await waitFor(() =>
			expect(put).toHaveBeenCalledWith(
				"/downloads/settings",
				expect.objectContaining({ seed_ratio_limit: 2 }),
			),
		);
		await waitFor(() =>
			expect(
				queryClient.getQueryData<DownloadSettings>([
					"download-settings",
				])?.seed_ratio_limit,
			).toBe(2),
		);

		// Opening the page again fills the form from the cache with the saved ratio, even
		// while the refetch of the settings has not answered.
		unmount();
		get.mockImplementation((url: string) => {
			if (url === "/downloads/settings") return new Promise(() => {});
			if (url === "/downloads/indexer-rules")
				return Promise.resolve({ data: [] });
			return Promise.reject(new Error(`unexpected request ${url}`));
		});
		render(
			<QueryClientProvider client={queryClient}>
				<DownloadSettingsPage />
			</QueryClientProvider>,
		);
		// Only the two time limits are still unset, and the ratio shows its saved value.
		await waitFor(() =>
			expect(screen.getAllByText("Set a limit")).toHaveLength(2),
		);
		expect(screen.getAllByDisplayValue("2").length).toBeGreaterThan(0);
	});
});
