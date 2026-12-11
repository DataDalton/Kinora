import { describe, expect, test, vi } from "vitest";

type Handler = (event: string, data: Record<string, unknown>) => void;
const instances: FakeHls[] = [];

class FakeHls {
	static isSupported = () => true;
	static Events = {
		ERROR: "hlsError",
		MANIFEST_PARSED: "manifestParsed",
		LEVEL_SWITCHED: "levelSwitched",
	};
	static ErrorTypes = {
		MEDIA_ERROR: "mediaError",
		NETWORK_ERROR: "networkError",
	};
	handlers: Record<string, Handler[]> = {};
	levels: Array<{ height?: number; bitrate: number }> = [];
	startLevel = -1;
	currentLevel = -1;
	loads: number[] = [];
	constructor(public options: Record<string, unknown>) {
		instances.push(this);
	}
	on(event: string, handler: Handler) {
		(this.handlers[event] ??= []).push(handler);
	}
	emit(event: string, data: Record<string, unknown> = {}) {
		for (const handler of this.handlers[event] ?? []) handler(event, data);
	}
	startLoad(position = -1) {
		this.loads.push(position);
	}
	loadSource() {}
	attachMedia() {}
	recoverMediaError() {}
	destroy() {}
}

vi.mock("hls.js", () => ({ default: FakeHls }));

async function attach(options: Record<string, unknown> = {}) {
	const { attachStream } = await import("@/lib/playback/attachStream");
	Object.defineProperty(window, "MediaSource", {
		configurable: true,
		value: class {},
	});
	await attachStream(
		document.createElement("video"),
		{ streamType: "hls", streamUrl: "/stream/s1/master.m3u8?t=tok" },
		{ startPosition: 0, onFatalError: () => {}, ...options },
	);
	return instances[instances.length - 1];
}

describe("adaptive streams", () => {
	test("loading waits for the manifest and starts on the highest variant", async () => {
		const onLevels = vi.fn();
		const onLevelSwitched = vi.fn();
		const hls = await attach({ onLevels, onLevelSwitched });
		expect(hls.options.autoStartLoad).toBe(false);
		expect(hls.loads).toEqual([]);
		hls.levels = [
			{ height: 720, bitrate: 3_000_000 },
			{ height: 1080, bitrate: 7_000_000 },
			{ height: 480, bitrate: 1_500_000 },
		];
		hls.emit(FakeHls.Events.MANIFEST_PARSED);
		expect(hls.startLevel).toBe(1);
		expect(hls.loads).toEqual([-1]);
		const [levels, control] = onLevels.mock.calls[0];
		expect(levels[1]).toEqual({
			index: 1,
			height: 1080,
			bitrate: 7_000_000,
		});
		control.setLevel(2);
		expect(hls.currentLevel).toBe(2);
		hls.emit(FakeHls.Events.LEVEL_SWITCHED, { level: 2 });
		expect(onLevelSwitched).toHaveBeenCalledWith(2);
	});

	test("a single variant loads without reporting levels", async () => {
		const onLevels = vi.fn();
		const hls = await attach({ onLevels });
		hls.levels = [{ height: 720, bitrate: 3_000_000 }];
		hls.emit(FakeHls.Events.MANIFEST_PARSED);
		expect(onLevels).not.toHaveBeenCalled();
		expect(hls.loads).toEqual([-1]);
		expect(hls.startLevel).toBe(-1);
	});

	test("loading starts at the session's start position", async () => {
		const hls = await attach({ startPosition: 252 });
		expect(hls.options.startPosition).toBe(252);
		hls.levels = [{ height: 720, bitrate: 3_000_000 }];
		hls.emit(FakeHls.Events.MANIFEST_PARSED);
		expect(hls.loads).toEqual([252]);
	});
});
