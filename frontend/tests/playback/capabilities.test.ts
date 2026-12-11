import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import {
	CAPABILITIES_CACHE_KEY,
	detectCapabilities,
	screenMaxHeight,
} from "@/lib/playback/capabilities";

// Types the fake browser accepts through MediaSource and through canPlayType.
let mseTypes: Set<string>;
let elementTypes: Set<string>;
let hdrDisplay: boolean;
let decodable: (config: MediaDecodingConfiguration) => boolean;
let outputChannelCount: number;
const isTypeSupported = vi.fn((type: string) => mseTypes.has(type));

function installBrowser({ withMse = true } = {}) {
	vi.stubGlobal("MediaSource", withMse ? { isTypeSupported } : undefined);
	vi.spyOn(HTMLMediaElement.prototype, "canPlayType").mockImplementation(
		(type: string) => (elementTypes.has(type) ? "probably" : ""),
	);
	Object.defineProperty(navigator, "mediaCapabilities", {
		configurable: true,
		value: {
			decodingInfo: vi.fn(async (config: MediaDecodingConfiguration) => ({
				supported: decodable(config),
				smooth: true,
				powerEfficient: true,
			})),
		},
	});
	vi.stubGlobal(
		"matchMedia",
		vi.fn((query: string) => ({
			matches: query === "(dynamic-range: high)" && hdrDisplay,
		})),
	);
	vi.stubGlobal(
		"AudioContext",
		class {
			destination = { maxChannelCount: outputChannelCount };
			close() {
				return Promise.resolve();
			}
		},
	);
}

function setScreen(width: number, height: number, ratio = 1) {
	vi.stubGlobal("screen", { width, height });
	vi.stubGlobal("devicePixelRatio", ratio);
}

beforeEach(() => {
	localStorage.clear();
	isTypeSupported.mockClear();
	mseTypes = new Set([
		'video/mp4; codecs="avc1.640028"',
		'video/mp4; codecs="hvc1.1.6.L120.90"',
		'audio/mp4; codecs="mp4a.40.2"',
		'audio/mp4; codecs="ec-3"',
		'video/mp4; codecs="hvc1.2.4.L153.B0"',
	]);
	elementTypes = new Set(["video/mp4", "audio/mpeg", "audio/flac"]);
	hdrDisplay = true;
	decodable = (config) =>
		config.video?.transferFunction === "pq" &&
		config.video.contentType.includes("hvc1");
	outputChannelCount = 2;
	setScreen(1920, 1080);
});

afterEach(() => {
	vi.unstubAllGlobals();
});

describe("device capability detection", () => {
	test("lists the codecs and containers the browser accepts", async () => {
		installBrowser();
		const capabilities = await detectCapabilities();
		expect(capabilities.videoCodecs).toEqual(["h264", "hevc"]);
		expect(capabilities.audioCodecs).toEqual([
			"aac",
			"mp3",
			"flac",
			"eac3",
		]);
		expect(capabilities.containers).toEqual(["mp4"]);
		expect(capabilities.mse).toBe(true);
		expect(capabilities.nativeHls).toBe(false);
	});

	test("reports HDR10 only when the decoder and the display both support it", async () => {
		installBrowser();
		const withDisplay = await detectCapabilities();
		expect(withDisplay.hdr).toEqual({
			hdr10: true,
			hlg: false,
			dolbyVision: false,
		});

		hdrDisplay = false;
		const withoutDisplay = await detectCapabilities();
		expect(withoutDisplay.hdr.hdr10).toBe(false);
	});

	test("passes the HDR fields to decodingInfo", async () => {
		installBrowser();
		await detectCapabilities();
		const calls = vi.mocked(navigator.mediaCapabilities.decodingInfo).mock
			.calls;
		const hdr10Call = calls.find(
			([config]) => config.video?.transferFunction === "pq",
		);
		expect(hdr10Call?.[0].video).toMatchObject({
			colorGamut: "rec2020",
			hdrMetadataType: "smpteSt2086",
		});
		expect(hdr10Call?.[0].type).toBe("media-source");
	});

	test("uses canPlayType for video codecs without MediaSource", async () => {
		elementTypes.add("application/vnd.apple.mpegurl");
		elementTypes.add('video/mp4; codecs="avc1.640028"');
		installBrowser({ withMse: false });
		const capabilities = await detectCapabilities();
		expect(capabilities.mse).toBe(false);
		expect(capabilities.nativeHls).toBe(true);
		expect(capabilities.videoCodecs).toEqual(["h264"]);
	});

	test("reuses the cached probe for the same browser", async () => {
		installBrowser();
		await detectCapabilities();
		const probeCalls = isTypeSupported.mock.calls.length;
		expect(localStorage.getItem(CAPABILITIES_CACHE_KEY)).not.toBeNull();

		await detectCapabilities();
		expect(isTypeSupported.mock.calls.length).toBe(probeCalls);
	});

	test("probes again when the cache is unreadable", async () => {
		installBrowser();
		localStorage.setItem(CAPABILITIES_CACHE_KEY, "{not json");
		const capabilities = await detectCapabilities();
		expect(capabilities.videoCodecs).toContain("h264");
	});

	test("still works when storage throws", async () => {
		installBrowser();
		vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
			throw new Error("blocked");
		});
		vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
			throw new Error("blocked");
		});
		const capabilities = await detectCapabilities();
		expect(capabilities.videoCodecs).toContain("h264");
	});

	test("reads multichannel output from the audio device", async () => {
		outputChannelCount = 6;
		installBrowser();
		expect((await detectCapabilities()).maxAudioChannels).toBe(6);
	});

	test("defaults to stereo", async () => {
		installBrowser();
		expect((await detectCapabilities()).maxAudioChannels).toBe(2);
	});

	test("matches the screen to a standard height in device pixels", () => {
		setScreen(1920, 1080);
		expect(screenMaxHeight()).toBe(1080);
		setScreen(2560, 1440, 1.5);
		expect(screenMaxHeight()).toBe(2160);
		setScreen(390, 844, 3);
		expect(screenMaxHeight()).toBe(1440);
		setScreen(1280, 720);
		expect(screenMaxHeight()).toBe(720);
	});
});
