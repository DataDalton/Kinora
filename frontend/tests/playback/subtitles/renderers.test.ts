import { beforeEach, describe, expect, test, vi } from "vitest";
import {
	createAssRenderer,
	createPgsRenderer,
	JASSUB_ASSETS,
	LIBPGS_WORKER_URL,
} from "@/lib/playback/subtitles/renderers";

// jsdom has no workers, wasm or OffscreenCanvas, so both libraries are replaced with
// recorders of what the player sets up.
const jassub = vi.hoisted(() => ({
	options: [] as Array<Record<string, unknown>>,
	instances: [] as Array<{
		timeOffset: number;
		destroy: ReturnType<typeof vi.fn>;
		resize: ReturnType<typeof vi.fn>;
	}>,
	failReady: false,
}));
vi.mock("jassub", () => ({
	default: class {
		timeOffset: number;
		ready: Promise<void>;
		destroy = vi.fn(async () => {});
		resize = vi.fn(async () => {});
		constructor(options: Record<string, unknown>) {
			jassub.options.push(options);
			this.timeOffset = options.timeOffset as number;
			this.ready = jassub.failReady
				? Promise.reject(new Error("no wasm"))
				: Promise.resolve();
			jassub.instances.push(this);
		}
	},
}));

const libpgs = vi.hoisted(() => ({
	options: [] as Array<Record<string, unknown>>,
	instances: [] as Array<{
		timeOffset: number;
		loadFromUrl: ReturnType<typeof vi.fn>;
		dispose: ReturnType<typeof vi.fn>;
	}>,
}));
vi.mock("libpgs", () => ({
	PgsRenderer: class {
		timeOffset: number;
		loadFromUrl = vi.fn(async () => {});
		dispose = vi.fn();
		constructor(options: Record<string, unknown>) {
			libpgs.options.push(options);
			this.timeOffset = options.timeOffset as number;
			libpgs.instances.push(this);
		}
	},
}));

const origin = window.location.origin;

beforeEach(() => {
	jassub.options.length = 0;
	jassub.instances.length = 0;
	jassub.failReady = false;
	libpgs.options.length = 0;
	libpgs.instances.length = 0;
	vi.unstubAllGlobals();
});

describe("subtitle renderers", () => {
	test("JASSUB gets the served worker files, the file's fonts and the delay", async () => {
		vi.stubGlobal(
			"fetch",
			vi.fn(async () => ({
				ok: true,
				json: async () => [
					{
						name: "A.ttf",
						mimetype: "font/ttf",
						url: "/stream/s/fonts/0",
					},
				],
			})),
		);
		const video = document.createElement("video");
		const canvas = document.createElement("canvas");
		const renderer = await createAssRenderer({
			video,
			canvas,
			url: "/stream/s/subs/4.ass?t=x",
			offsetSeconds: 1.5,
			fontsUrl: "/stream/s/fonts?t=x",
		});
		const options = jassub.options[0];
		expect(options).toMatchObject({
			video,
			canvas,
			subUrl: `${origin}/stream/s/subs/4.ass?t=x`,
			workerUrl: `${origin}${JASSUB_ASSETS.workerUrl}`,
			wasmUrl: `${origin}${JASSUB_ASSETS.wasmUrl}`,
			wasmWorkerUrl: `${origin}${JASSUB_ASSETS.wasmWorkerUrl}`,
			modernWasmUrl: `${origin}${JASSUB_ASSETS.modernWasmUrl}`,
			modernWasmWorkerUrl: `${origin}${JASSUB_ASSETS.modernWasmWorkerUrl}`,
			fonts: [`${origin}/stream/s/fonts/0`],
			defaultFont: "liberation sans",
			timeOffset: -1.5,
		});
		expect(options.availableFonts).toEqual({
			"liberation sans": `${origin}${JASSUB_ASSETS.defaultFontUrl}`,
		});

		renderer.setOffset(-0.25);
		expect(jassub.instances[0].timeOffset).toBe(0.25);
		renderer.destroy();
		expect(jassub.instances[0].destroy).toHaveBeenCalled();
	});

	test("JASSUB uses the session's cacheable font links without listing the fonts", async () => {
		const fetchSpy = vi.fn();
		vi.stubGlobal("fetch", fetchSpy);
		await createAssRenderer({
			video: document.createElement("video"),
			canvas: document.createElement("canvas"),
			url: "/stream/s/subs/4.ass?t=x",
			offsetSeconds: 0,
			fontsUrl: "/stream/s/fonts?t=x",
			fonts: [
				{
					name: "A.ttf",
					mimetype: "font/ttf",
					url: "/stream/fonts/12/3?v=abc&t=f",
				},
			],
		});
		expect(jassub.options[0].fonts).toEqual([
			`${origin}/stream/fonts/12/3?v=abc&t=f`,
		]);
		expect(fetchSpy).not.toHaveBeenCalled();
	});

	test("JASSUB setup failures reject and clean up", async () => {
		jassub.failReady = true;
		await expect(
			createAssRenderer({
				video: document.createElement("video"),
				canvas: document.createElement("canvas"),
				url: "/a.ass",
				offsetSeconds: 0,
			}),
		).rejects.toThrow("no wasm");
		expect(jassub.instances[0].destroy).toHaveBeenCalled();
		expect(jassub.options[0].fonts).toEqual([]);
	});

	test("libpgs loads the .sup stream with the served worker and the delay", async () => {
		const video = document.createElement("video");
		const canvas = document.createElement("canvas");
		const renderer = await createPgsRenderer({
			video,
			canvas,
			url: "/stream/s/subs/5.sup?t=x",
			offsetSeconds: 2,
		});
		expect(libpgs.options[0]).toMatchObject({
			video,
			canvas,
			workerUrl: `${origin}${LIBPGS_WORKER_URL}`,
			aspectRatio: "contain",
			timeOffset: -2,
		});
		expect(libpgs.instances[0].loadFromUrl).toHaveBeenCalledWith(
			`${origin}/stream/s/subs/5.sup?t=x`,
		);
		renderer.setOffset(0.5);
		expect(libpgs.instances[0].timeOffset).toBe(-0.5);
		renderer.destroy();
		expect(libpgs.instances[0].dispose).toHaveBeenCalled();
	});
});
