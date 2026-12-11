import { fireEvent, screen, waitFor } from "@testing-library/react";
import type { AxiosAdapter, InternalAxiosRequestConfig } from "axios";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { useState } from "react";
import PictureQualitySection, {
	DEFAULT_PICTURE_SETTINGS,
	type PictureSettings,
} from "@/components/watch/PictureQualitySection";
import RemoteBandwidthSettings from "@/components/RemoteBandwidthSettings";
import { api } from "@/lib/api";
import { renderWithClient } from "../renderWithClient";

const OPTIONS = {
	hdrModes: [
		{ value: "auto", label: "Automatic", description: null },
		{ value: "alwaysSdr", label: "Always standard dynamic range" },
		{ value: "preferHdr", label: "Prefer HDR" },
	],
	toneMappings: [
		{
			value: "auto",
			label: "Automatic",
			description: "Hable on this server",
		},
		{ value: "hable", label: "Hable" },
		{ value: "mobius", label: "Mobius" },
	],
	toneMapFilter: "lut3d",
	dolbyVision: "libplacebo-software",
	qualityLevels: [
		{ value: "original", label: "Original" },
		{ value: "1080", label: "1080p" },
		{ value: "720", label: "720p" },
	],
};
const FILES = [
	{
		fileId: 7,
		title: "Bright Film",
		fileName: "bright.mkv",
		hdrType: "DV",
		dolbyVisionProfile: 5,
		duration: 400,
	},
];

describe("profile picture settings", () => {
	const originalAdapter = api.defaults.adapter;
	let sent: InternalAxiosRequestConfig[] = [];

	beforeEach(() => {
		sent = [];
		globalThis.URL.createObjectURL = vi.fn(() => "blob:preview");
		globalThis.URL.revokeObjectURL = vi.fn();
		api.defaults.adapter = (async (config: InternalAxiosRequestConfig) => {
			sent.push(config);
			const url = config.url ?? "";
			const data = url.endsWith("/quality-options")
				? OPTIONS
				: url.endsWith("/hdr-files")
					? FILES
					: url.endsWith("/hdr-preview")
						? new Blob(["png"])
						: { value: "20" };
			return { data, status: 200, statusText: "", headers: {}, config };
		}) as AxiosAdapter;
	});

	afterEach(() => {
		api.defaults.adapter = originalAdapter;
	});

	function Harness({
		onChange,
	}: {
		onChange: (value: PictureSettings) => void;
	}) {
		const [settings, setSettings] = useState(DEFAULT_PICTURE_SETTINGS);
		return (
			<PictureQualitySection
				settings={settings}
				onChange={(next) => {
					setSettings(next);
					onChange(next);
				}}
				dropdownClass="w-full"
			/>
		);
	}

	test("changes the tone mapping and the remote cap and previews a frame", async () => {
		const onChange = vi.fn();
		renderWithClient(<Harness onChange={onChange} />);
		fireEvent.click(screen.getByRole("button", { name: "Tone mapping" }));
		fireEvent.click(await screen.findByRole("option", { name: "Mobius" }));
		expect(onChange).toHaveBeenLastCalledWith(
			expect.objectContaining({ toneMapping: "mobius" }),
		);
		fireEvent.click(
			screen.getByRole("button", {
				name: "Highest quality away from home",
			}),
		);
		fireEvent.click(screen.getByRole("option", { name: "720p" }));
		expect(onChange).toHaveBeenLastCalledWith(
			expect.objectContaining({
				remoteMaxQuality: "720",
				toneMapping: "mobius",
			}),
		);
		fireEvent.click(
			await screen.findByRole("button", { name: "Show preview" }),
		);
		const image = await screen.findByRole("img");
		expect(image.getAttribute("src")).toBe("blob:preview");
		const preview = sent.find((config) =>
			config.url?.endsWith("/hdr-preview"),
		);
		expect(preview?.params).toEqual({
			fileId: 7,
			position: 100,
			toneMapping: "mobius",
		});
	});

	test("saves the shared remote upload", async () => {
		renderWithClient(<RemoteBandwidthSettings />);
		const input = (await screen.findByLabelText(
			"Upload for viewers away from home in megabits per second",
		)) as HTMLInputElement;
		await waitFor(() => expect(input.value).toBe("20"));
		fireEvent.change(input, { target: { value: "35" } });
		fireEvent.click(screen.getByRole("button", { name: "Save" }));
		await waitFor(() =>
			expect(sent.some((config) => config.method === "put")).toBe(true),
		);
		const put = sent.find((config) => config.method === "put");
		expect(put?.url).toBe("/settings/playback_remote_bandwidth_mbps");
		expect(JSON.parse(String(put?.data))).toEqual({ value: "35" });
	});
});
