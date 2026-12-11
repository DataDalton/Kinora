import { describe, expect, test } from "vitest";
import {
	isSameOriginSource,
	MusicGainGraph,
	type AudioContextLike,
} from "@/lib/playback/gainGraph";
import {
	gainedVolume,
	gainFactor,
	LIMITER_RATIO,
	limiterMakeupDb,
	limiterThresholdDb,
	NO_GAIN,
	planOf,
	UNKNOWN_PEAK_CEILING_DB,
} from "@/lib/playback/replayGain";

const ORIGIN = "https://kinora.example";

describe("ReplayGain math", () => {
	test("turns decibels into a linear factor, raising gains included", () => {
		expect(gainFactor(null)).toBe(1);
		expect(gainFactor(undefined)).toBe(1);
		expect(gainFactor(Number.NaN)).toBe(1);
		expect(gainFactor(0)).toBe(1);
		expect(gainFactor(-20)).toBeCloseTo(0.1, 6);
		expect(gainFactor(20)).toBeCloseTo(10, 6);
		expect(gainFactor(6)).toBeCloseTo(1.995, 3);
	});

	test("the element volume fallback caps a raising gain at full volume", () => {
		expect(gainedVolume(0.5, gainFactor(-6))).toBeCloseTo(0.2506, 3);
		expect(gainedVolume(0.8, gainFactor(6))).toBe(1);
		expect(gainedVolume(1, gainFactor(12))).toBe(1);
		expect(gainedVolume(-1, 1)).toBe(0);
	});

	test("off mode and missing gains apply nothing", () => {
		expect(planOf(null)).toEqual(NO_GAIN);
		expect(planOf({ mode: "off", gainDb: 4, trackPeak: 0.5 })).toEqual(
			NO_GAIN,
		);
		expect(planOf({ mode: "track", gainDb: null, trackPeak: 0.5 })).toEqual(
			NO_GAIN,
		);
	});

	test("track mode limits by the track peak", () => {
		expect(
			planOf({
				mode: "track",
				gainDb: 5,
				trackGain: 5,
				trackPeak: 0.4,
				albumGain: 2,
				albumPeak: 0.9,
			}),
		).toEqual({ gainDb: 5, peak: 0.4 });
	});

	test("album mode uses the album peak, or the track peak without an album gain", () => {
		const gain = {
			mode: "album" as const,
			gainDb: 2,
			trackGain: 5,
			trackPeak: 0.4,
			albumGain: 2,
			albumPeak: 0.9,
		};
		expect(planOf(gain)).toEqual({ gainDb: 2, peak: 0.9 });
		expect(planOf({ ...gain, albumGain: null, gainDb: 5 })).toEqual({
			gainDb: 5,
			peak: 0.4,
		});
		expect(planOf({ ...gain, albumPeak: null })).toEqual({
			gainDb: 2,
			peak: 0.4,
		});
	});

	test("the limiter threshold sits at the peak after gain and never above full scale", () => {
		// A peak of half scale is about -6 dBFS, and 4 dB of gain lifts it to about -2 dBFS.
		expect(limiterThresholdDb({ gainDb: 4, peak: 0.5 })).toBeCloseTo(
			20 * Math.log10(0.5) + 4,
			6,
		);
		expect(limiterThresholdDb({ gainDb: 12, peak: 0.5 })).toBe(0);
		expect(limiterThresholdDb({ gainDb: -6, peak: 1 })).toBeCloseTo(-6, 6);
		expect(limiterThresholdDb({ gainDb: 3, peak: null })).toBe(
			UNKNOWN_PEAK_CEILING_DB,
		);
		expect(limiterThresholdDb({ gainDb: -3, peak: null })).toBe(0);
		expect(limiterThresholdDb(NO_GAIN)).toBe(0);
		expect(limiterThresholdDb({ gainDb: -200, peak: 0.001 })).toBe(-100);
	});

	test("the compressor's own makeup gain is taken back out", () => {
		expect(limiterMakeupDb(0)).toBeCloseTo(0, 9);
		const threshold = -10;
		const fullRange = threshold * (1 - 1 / LIMITER_RATIO);
		expect(limiterMakeupDb(threshold)).toBeCloseTo(-fullRange * 0.6, 9);
		expect(limiterMakeupDb(threshold)).toBeGreaterThan(0);
	});
});

describe("isSameOriginSource", () => {
	test("relative, blob and empty sources are the page's own", () => {
		expect(isSameOriginSource("/stream/abc/file?t=1", ORIGIN)).toBe(true);
		expect(isSameOriginSource(`${ORIGIN}/stream/x`, ORIGIN)).toBe(true);
		expect(
			isSameOriginSource("blob:https://kinora.example/1", ORIGIN),
		).toBe(true);
		expect(isSameOriginSource("", ORIGIN)).toBe(true);
		expect(isSameOriginSource(null, ORIGIN)).toBe(true);
	});

	test("another origin is not", () => {
		expect(isSameOriginSource("https://other.example/a.mp3", ORIGIN)).toBe(
			false,
		);
		expect(isSameOriginSource("https://other.example/a.mp3", null)).toBe(
			false,
		);
	});
});

interface FakeNode {
	kind: string;
	connections: FakeNode[];
	connect(destination: FakeNode): FakeNode;
	gain: { value: number };
	threshold: { value: number };
	knee: { value: number };
	ratio: { value: number };
	attack: { value: number };
	release: { value: number };
}

function fakeNode(kind: string): FakeNode {
	const node: FakeNode = {
		kind,
		connections: [],
		connect(destination) {
			node.connections.push(destination);
			return destination;
		},
		gain: { value: 1 },
		threshold: { value: -24 },
		knee: { value: 30 },
		ratio: { value: 12 },
		attack: { value: 0.003 },
		release: { value: 0.25 },
	};
	return node;
}

class FakeContext {
	state = "suspended";
	destination = fakeNode("destination");
	sources: FakeNode[] = [];
	captured = new Set<HTMLMediaElement>();
	failSource = false;
	resumeCalls = 0;

	async resume() {
		this.resumeCalls++;
		this.state = "running";
	}

	createMediaElementSource(element: HTMLMediaElement) {
		if (this.failSource) throw new Error("not allowed");
		if (this.captured.has(element))
			throw new Error("InvalidStateError: already connected");
		this.captured.add(element);
		const node = fakeNode("source");
		this.sources.push(node);
		return node;
	}

	createGain() {
		return fakeNode("gain");
	}

	createDynamicsCompressor() {
		return fakeNode("compressor");
	}
}

function graphWith(context: FakeContext | null) {
	let made = 0;
	const graph = new MusicGainGraph({
		createContext: () => {
			made++;
			return context as unknown as AudioContextLike | null;
		},
		pageOrigin: () => ORIGIN,
	});
	return { graph, made: () => made };
}

const flush = () => new Promise((resolve) => setTimeout(resolve, 0));

describe("MusicGainGraph", () => {
	test("uses the element volume until the context runs", () => {
		const context = new FakeContext();
		const { graph } = graphWith(context);
		const audio = document.createElement("audio");
		expect(graph.apply(audio, { gainDb: 6, peak: 0.3 }, 0.8, false)).toBe(
			"element",
		);
		expect(audio.volume).toBe(1);
		graph.apply(audio, { gainDb: -6, peak: 0.3 }, 0.5, true);
		expect(audio.volume).toBeCloseTo(0.2506, 3);
		expect(audio.muted).toBe(true);
		expect(context.sources).toHaveLength(0);
	});

	test("routes each element through gain, limiter and volume once the context runs", async () => {
		const context = new FakeContext();
		const { graph } = graphWith(context);
		const first = document.createElement("audio");
		const second = document.createElement("audio");
		graph.apply(first, { gainDb: 6, peak: 0.3 }, 0.5, false);
		graph.apply(second, NO_GAIN, 0.5, false);
		graph.activate();
		await flush();
		expect(context.resumeCalls).toBe(1);
		expect(graph.isRouted(first)).toBe(true);
		expect(graph.isRouted(second)).toBe(true);
		expect(context.sources).toHaveLength(2);

		const [source] = context.sources;
		const replayGain = source.connections[0];
		const limiter = replayGain.connections[0];
		const volume = limiter.connections[0];
		expect(replayGain.kind).toBe("gain");
		expect(limiter.kind).toBe("compressor");
		expect(volume.kind).toBe("gain");
		expect(volume.connections[0]).toBe(context.destination);

		// A raising gain goes past the element's full volume.
		expect(replayGain.gain.value).toBeCloseTo(gainFactor(6), 6);
		const threshold = limiterThresholdDb({ gainDb: 6, peak: 0.3 });
		expect(limiter.threshold.value).toBeCloseTo(threshold, 6);
		expect(limiter.ratio.value).toBe(LIMITER_RATIO);
		expect(limiter.knee.value).toBe(0);
		expect(limiter.attack.value).toBeLessThanOrEqual(0.001);
		expect(volume.gain.value).toBeCloseTo(
			0.5 * gainFactor(-limiterMakeupDb(threshold)),
			6,
		);
		expect(first.volume).toBe(1);
		expect(first.muted).toBe(false);
	});

	test("captures an element once across track changes, and mute silences the volume gain", async () => {
		const context = new FakeContext();
		context.state = "running";
		const { graph } = graphWith(context);
		const audio = document.createElement("audio");
		graph.activate();
		expect(graph.apply(audio, { gainDb: 3, peak: 0.5 }, 1, false)).toBe(
			"graph",
		);
		graph.prepareSource(audio, "/stream/next/file?t=2");
		graph.apply(audio, { gainDb: -4, peak: 0.9 }, 1, true);
		expect(context.sources).toHaveLength(1);
		const volume =
			context.sources[0].connections[0].connections[0].connections[0];
		expect(volume.gain.value).toBe(0);
		expect(context.sources[0].connections[0].gain.value).toBeCloseTo(
			gainFactor(-4),
			6,
		);
	});

	test("falls back to the element volume where Web Audio is missing", () => {
		const { graph, made } = graphWith(null);
		const audio = document.createElement("audio");
		graph.activate();
		graph.activate();
		expect(made()).toBe(1);
		expect(graph.apply(audio, { gainDb: 9, peak: 0.2 }, 0.4, false)).toBe(
			"element",
		);
		expect(audio.volume).toBe(gainedVolume(0.4, gainFactor(9)));
	});

	test("falls back to the element volume when capturing throws", () => {
		const context = new FakeContext();
		context.state = "running";
		context.failSource = true;
		const { graph } = graphWith(context);
		const audio = document.createElement("audio");
		graph.activate();
		expect(graph.apply(audio, { gainDb: -6, peak: 1 }, 1, false)).toBe(
			"element",
		);
		expect(audio.volume).toBeCloseTo(gainFactor(-6), 6);
	});

	test("leaves an element on another origin outside the graph", () => {
		const context = new FakeContext();
		context.state = "running";
		const { graph } = graphWith(context);
		const audio = document.createElement("audio");
		graph.activate();
		graph.prepareSource(audio, "https://other.example/song.mp3");
		expect(graph.apply(audio, { gainDb: 3, peak: 0.5 }, 1, false)).toBe(
			"element",
		);
		expect(context.sources).toHaveLength(0);
		expect(audio.getAttribute("crossorigin")).toBeNull();
		// Back on the page's origin it joins the graph.
		graph.prepareSource(audio, "/stream/abc/file?t=1");
		expect(graph.apply(audio, { gainDb: 3, peak: 0.5 }, 1, false)).toBe(
			"graph",
		);
	});

	test("asks for CORS when an element already in the graph loads another origin", () => {
		const context = new FakeContext();
		context.state = "running";
		const { graph } = graphWith(context);
		const audio = document.createElement("audio");
		graph.activate();
		graph.apply(audio, NO_GAIN, 1, false);
		graph.prepareSource(audio, "https://other.example/song.mp3");
		expect(audio.crossOrigin).toBe("anonymous");
		graph.prepareSource(audio, "/stream/abc/file?t=1");
		expect(audio.getAttribute("crossorigin")).toBeNull();
	});
});
