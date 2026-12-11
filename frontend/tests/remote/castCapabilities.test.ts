import { describe, expect, test } from "vitest";
import {
	CHROMECAST_CAPABILITIES,
	CHROMECAST_HEVC_CAPABILITIES,
	castCapabilitiesFor,
	castReceiverDecodesHevc,
} from "@/lib/remote/cast";

const VIDEO = ["video_out", "audio_out"];

describe("Chromecast HEVC decision", () => {
	test.each([
		["Chromecast Ultra", { modelName: "Chromecast Ultra" }],
		[
			"Chromecast with Google TV",
			{ modelName: "Chromecast with Google TV" },
		],
		["Google TV Streamer", { modelName: "Google TV Streamer" }],
		["an Android TV set", { modelName: "BRAVIA Android TV" }],
		[
			"a default named Ultra without a model name",
			{ friendlyName: "Chromecast Ultra", capabilities: VIDEO },
		],
	])("%s decodes HEVC", (_label, receiver) => {
		expect(castReceiverDecodesHevc(receiver)).toBe(true);
		expect(castCapabilitiesFor(receiver).videoCodecs).toEqual([
			"h264",
			"hevc",
		]);
	});

	test.each([
		["a first generation Chromecast", { modelName: "Chromecast" }],
		[
			"a renamed receiver",
			{ friendlyName: "Bedroom TV", capabilities: VIDEO },
		],
		[
			"a Google TV receiver without video output",
			{ modelName: "Google TV Streamer", capabilities: ["audio_out"] },
		],
		["a receiver the SDK did not describe", null],
	])("%s gets H.264 only", (_label, receiver) => {
		expect(castReceiverDecodesHevc(receiver)).toBe(false);
		expect(castCapabilitiesFor(receiver)).toBe(CHROMECAST_CAPABILITIES);
	});

	test("the model name wins over the device name", () => {
		expect(
			castReceiverDecodesHevc({
				modelName: "Chromecast",
				friendlyName: "Google TV room",
				capabilities: VIDEO,
			}),
		).toBe(false);
	});

	test("both profiles share audio and container support", () => {
		expect(CHROMECAST_HEVC_CAPABILITIES.audioCodecs).toEqual(
			CHROMECAST_CAPABILITIES.audioCodecs,
		);
		expect(CHROMECAST_HEVC_CAPABILITIES.containers).toEqual(
			CHROMECAST_CAPABILITIES.containers,
		);
	});
});
