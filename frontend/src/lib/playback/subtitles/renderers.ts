import {
	absoluteUrl,
	listSubtitleFonts,
	type SubtitleFont,
} from "../../api/subtitles";

// Files that scripts/buildSubtitleAssets.mjs puts into public/ before dev and build. The
// JASSUB worker is bundled there because Turbopack breaks the worker's import() of its
// wasm loader. The wasm builds, their loaders and the default font are served unchanged.
const SUBTITLE_ASSET_BASE = "/subtitle-renderers";
export const JASSUB_ASSETS = {
	workerUrl: `${SUBTITLE_ASSET_BASE}/jassub/jassub-renderer-worker.js`,
	wasmUrl: `${SUBTITLE_ASSET_BASE}/jassub/jassub-worker.wasm`,
	wasmWorkerUrl: `${SUBTITLE_ASSET_BASE}/jassub/jassub-worker.js`,
	modernWasmUrl: `${SUBTITLE_ASSET_BASE}/jassub/jassub-worker-modern.wasm`,
	modernWasmWorkerUrl: `${SUBTITLE_ASSET_BASE}/jassub/jassub-worker-modern.js`,
	defaultFontUrl: `${SUBTITLE_ASSET_BASE}/jassub/default.woff2`,
};
export const LIBPGS_WORKER_URL = `${SUBTITLE_ASSET_BASE}/libpgs/libpgs.worker.js`;

// The font JASSUB falls back to when a style names a font the file does not carry.
const DEFAULT_FONT_NAME = "liberation sans";

// A running canvas subtitle renderer.
export interface SubtitleRenderer {
	// Delay in seconds. Positive shows subtitles later.
	setOffset(offsetSeconds: number): void;
	destroy(): void;
}

export interface CanvasRendererOptions {
	video: HTMLVideoElement;
	canvas: HTMLCanvasElement;
	url: string;
	offsetSeconds: number;
}

// Draws an ASS or SSA track with JASSUB, loading the fonts attached to the file first. Fonts
// from the session carry cacheable links and need no list request. Without them the fonts
// are listed through fontsUrl.
export async function createAssRenderer(
	options: CanvasRendererOptions & {
		fontsUrl?: string | null;
		fonts?: SubtitleFont[] | null;
	},
): Promise<SubtitleRenderer> {
	const sessionFonts = options.fonts?.length
		? options.fonts.map((font) => ({
				...font,
				url: absoluteUrl(font.url),
			}))
		: null;
	const [{ default: JASSUB }, fonts] = await Promise.all([
		import("jassub"),
		sessionFonts
			? Promise.resolve(sessionFonts)
			: options.fontsUrl
				? listSubtitleFonts(options.fontsUrl).catch(() => [])
				: Promise.resolve([]),
	]);
	// Both renderers read the media time plus their offset, so a delay is a negative offset.
	const instance = new JASSUB({
		video: options.video,
		canvas: options.canvas,
		subUrl: absoluteUrl(options.url),
		workerUrl: absoluteUrl(JASSUB_ASSETS.workerUrl),
		wasmUrl: absoluteUrl(JASSUB_ASSETS.wasmUrl),
		wasmWorkerUrl: absoluteUrl(JASSUB_ASSETS.wasmWorkerUrl),
		modernWasmUrl: absoluteUrl(JASSUB_ASSETS.modernWasmUrl),
		modernWasmWorkerUrl: absoluteUrl(JASSUB_ASSETS.modernWasmWorkerUrl),
		fonts: fonts.map((font) => font.url),
		availableFonts: {
			[DEFAULT_FONT_NAME]: absoluteUrl(JASSUB_ASSETS.defaultFontUrl),
		},
		defaultFont: DEFAULT_FONT_NAME,
		timeOffset: -options.offsetSeconds,
	});
	try {
		await instance.ready;
	} catch (error) {
		void instance.destroy().catch(() => {});
		throw error;
	}
	return {
		setOffset(offsetSeconds) {
			instance.timeOffset = -offsetSeconds;
			// A paused video draws no new frames, so the shifted subtitle is drawn now.
			if (options.video.paused)
				void instance.resize(true).catch(() => {});
		},
		destroy() {
			void instance.destroy().catch(() => {});
		},
	};
}

// Draws a PGS track from a .sup stream with libpgs, sized like the video.
export async function createPgsRenderer(
	options: CanvasRendererOptions,
): Promise<SubtitleRenderer> {
	const { PgsRenderer } = await import("libpgs");
	const renderer = new PgsRenderer({
		video: options.video,
		canvas: options.canvas,
		workerUrl: absoluteUrl(LIBPGS_WORKER_URL),
		aspectRatio: "contain",
		timeOffset: -options.offsetSeconds,
	});
	try {
		await renderer.loadFromUrl(absoluteUrl(options.url));
	} catch (error) {
		renderer.dispose();
		throw error;
	}
	return {
		setOffset(offsetSeconds) {
			renderer.timeOffset = -offsetSeconds;
		},
		destroy() {
			renderer.dispose();
		},
	};
}
