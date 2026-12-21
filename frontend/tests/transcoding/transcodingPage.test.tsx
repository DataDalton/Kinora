import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import { api } from "@/lib/api";
import TranscodingPage, {
	type TranscodingOptions,
} from "@/app/transcoding/page";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => ({
	api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
}));
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({ hasPermission: () => true }),
}));
const replace = vi.hoisted(() => vi.fn());
vi.mock("next/navigation", () => ({
	useRouter: () => ({ push: vi.fn(), replace }),
}));

// Values no hard coded list in the frontend holds, so any of them on screen came from the API.
const OPTIONS: TranscodingOptions = {
	video_codecs: [{ value: "codec-api", label: "Codec-From-Api" }],
	containers: [{ value: "box-api", label: "Container-From-Api" }],
	quality_modes: [
		{ value: "mode-api", label: "Mode-From-Api", min: 7, max: 77 },
		{ value: "none-api", label: "No-Value-Mode", min: null, max: null },
	],
	audio_codecs: [{ value: "audio-api", label: "Audio-From-Api" }],
	audio_channels: [{ value: "original", label: "Original" }],
	resolutions: [{ value: "res-api", label: "Resolution-From-Api" }],
	trigger_types: [
		{ value: "trigger-api", label: "Trigger-From-Api" },
		{ value: "other-trigger", label: "Other-Trigger" },
	],
	output_actions: [{ value: "action-api", label: "Action-From-Api" }],
	media_types: ["kind-api"],
	profile_defaults: {
		container: "box-api",
		video_codec: "codec-api",
		video_quality_mode: "mode-api",
		video_quality_value: 33,
		audio_codec: "audio-api",
		resolution: "res-api",
	},
	rule_defaults: {
		trigger_type: "trigger-api",
		output_action: "action-api",
		media_types: ["kind-api"],
	},
};

const PROFILE = {
	id: 9,
	name: "Profile-One",
	container: "box-api",
	videoCodec: "codec-api",
	videoQualityMode: "mode-api",
	videoQualityValue: 33,
	audioCodec: "audio-api",
	resolution: "res-api",
	isSystem: false,
};

const get = vi.mocked(api.get);
const post = vi.mocked(api.post);

beforeEach(() => {
	get.mockReset();
	post.mockReset();
	replace.mockReset();
	window.history.replaceState(null, "", "/transcoding");
	get.mockImplementation(async (url: string) => {
		if (url === "/transcoding/options") return { data: OPTIONS };
		if (url === "/transcoding/jobs/page")
			return { data: { items: [], total: 0 } };
		if (url === "/transcoding/profiles") return { data: [PROFILE] };
		return { data: [] };
	});
	post.mockResolvedValue({ data: {} });
});

async function openTab(tab: string, button: string) {
	renderWithClient(<TranscodingPage />);
	fireEvent.click(screen.getByText(tab));
	await waitFor(() =>
		expect(
			get.mock.calls.some(([url]) => url === "/transcoding/options"),
		).toBe(true),
	);
	const opener = await screen.findByRole("button", { name: button });
	await waitFor(() => fireEvent.click(opener));
	return opener;
}

describe("Transcoding page", () => {
	test("the profile form offers the options and defaults from the API", async () => {
		await openTab("Profiles", "New Profile");
		await screen.findByText("Create Transcoding Profile");
		expect(
			screen.getByRole("button", { name: "Video Codec" }).textContent,
		).toContain("Codec-From-Api");
		expect(
			screen.getByRole("button", { name: "Container" }).textContent,
		).toContain("Container-From-Api");
		expect(
			screen.getByRole("button", { name: "Resolution" }).textContent,
		).toContain("Resolution-From-Api");
		expect(screen.getByDisplayValue("33")).toBeTruthy();
	});

	test("the quality value range comes from the API", async () => {
		await openTab("Profiles", "New Profile");
		await screen.findByText("Create Transcoding Profile");
		expect(screen.getByText(/Range: 7-77/)).toBeTruthy();
		fireEvent.change(screen.getByDisplayValue("33"), {
			target: { value: "78" },
		});
		expect(screen.getByText("Value must be between 7-77")).toBeTruthy();
	});

	test("a new profile posts camelCase keys", async () => {
		await openTab("Profiles", "New Profile");
		await screen.findByText("Create Transcoding Profile");
		fireEvent.change(
			screen.getByPlaceholderText("My Transcoding Profile"),
			{ target: { value: "Mine" } },
		);
		fireEvent.click(screen.getByRole("button", { name: "Save Profile" }));
		await waitFor(() =>
			expect(post).toHaveBeenCalledWith(
				"/transcoding/profiles",
				expect.objectContaining({
					name: "Mine",
					videoCodec: "codec-api",
					videoQualityMode: "mode-api",
					videoQualityValue: 33,
					audioCodec: "audio-api",
				}),
			),
		);
	});

	test("a new rule posts camelCase keys with the API defaults", async () => {
		await openTab("Automatic Rules", "New Rule");
		await screen.findByText("Create Transcoding Rule");
		expect(
			screen.getByRole("button", { name: "Trigger" }).textContent,
		).toContain("Trigger-From-Api");
		expect(screen.getByRole("button", { name: "kind-api" })).toBeTruthy();
		fireEvent.change(
			screen.getByPlaceholderText("Auto transcode large files"),
			{ target: { value: "Rule-One" } },
		);
		fireEvent.click(screen.getByRole("button", { name: "Profile" }));
		fireEvent.click(screen.getByRole("option", { name: "Profile-One" }));
		fireEvent.click(screen.getByRole("button", { name: "Save Rule" }));
		await waitFor(() =>
			expect(post).toHaveBeenCalledWith(
				"/transcoding/rules",
				expect.objectContaining({
					name: "Rule-One",
					triggerType: "trigger-api",
					profileId: 9,
					outputAction: "action-api",
					mediaTypes: ["kind-api"],
					useMediaProfileNaming: true,
				}),
			),
		);
	});
});

const HARDWARE = {
	kind: "nvidia",
	device: "0",
	encoders: ["h264_nvenc", "hevc_nvenc", "libx264", "libx265"],
	decoders: ["h264", "hevc"],
	filters: ["scale_cuda", "lut3d"],
	toneMapFilter: "lut3d",
	notes: ["Docker Desktop on Windows gives containers no Vulkan driver."],
	encoderSessionLimit: 12,
};

describe("Transcoding hardware tab", () => {
	beforeEach(() => {
		get.mockImplementation(async (url: string) => {
			if (url === "/transcoding/options") return { data: OPTIONS };
			if (url === "/transcoding/jobs/page")
				return { data: { items: [], total: 0 } };
			if (url === "/transcoding/hardware/pipeline")
				return { data: { stream: HARDWARE, transcode: null } };
			if (url === "/transcoding/hardware")
				return {
					data: [
						{
							id: 1,
							deviceType: "nvidia",
							deviceIndex: 0,
							deviceName: "GeForce RTX 4090",
							isAvailable: true,
						},
					],
				};
			return { data: [] };
		});
	});

	test("the detected GPU and what each service tested live in the hardware tab", async () => {
		renderWithClient(<TranscodingPage />);
		expect(screen.queryByText("Detect Hardware")).toBeNull();
		fireEvent.click(screen.getByText("Hardware"));
		expect(screen.getByText("Detect Hardware")).toBeTruthy();
		expect(await screen.findByText("GeForce RTX 4090")).toBeTruthy();
		expect(
			await screen.findByText("Playback (stream service)"),
		).toBeTruthy();
		expect(
			screen.getByText("h264_nvenc (GPU), libx264 (CPU)"),
		).toBeTruthy();
		expect(screen.getByText("Lookup table on the CPU")).toBeTruthy();
		expect(
			screen.getByText(
				"Docker Desktop on Windows gives containers no Vulkan driver.",
			),
		).toBeTruthy();
		expect(
			screen.getByText(
				"Not reported yet. Press Detect Hardware to test it.",
			),
		).toBeTruthy();
	});

	test("the page holds only transcode jobs, profiles, rules and hardware", () => {
		renderWithClient(<TranscodingPage />);
		for (const moved of ["Settings", "Now playing", "Compute pool"])
			expect(screen.queryByRole("button", { name: moved })).toBeNull();
		expect(screen.queryByText("Conversions while playing")).toBeNull();
	});

	test.each([
		["settings", "/settings?section=streaming"],
		["now-playing", "/activity"],
		["nowplaying", "/activity"],
		["pool", "/settings?section=compute-pool"],
	])("an older link to the %s tab goes to its new place", async (tab, to) => {
		window.history.replaceState(null, "", `/transcoding?tab=${tab}`);
		renderWithClient(<TranscodingPage />);
		await waitFor(() => expect(replace).toHaveBeenCalledWith(to));
	});
});
