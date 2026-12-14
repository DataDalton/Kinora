import { describe, expect, test } from "vitest";
import {
	DEFAULT_AUDIO_SETTINGS,
	type AudioSettings,
} from "@/lib/api/playerSettings";
import {
	channelMatrix,
	balanceMatrix,
	channelRoles,
	dbToGain,
	dialogPeakDb,
	eqFilters,
	MINUS_3_DB,
	mixOutputRoles,
	needsAudioGraph,
	nightCompressor,
	nightDynamics,
	limiterDynamics,
	outputLimiter,
	webDelaySeconds,
} from "@/lib/playback/audioProcessing";
import {
	DYNAMICS_WORKLET_URL,
	VideoAudioGraph,
	type VideoAudioContextLike,
	type VideoAudioState,
} from "@/lib/playback/videoAudioGraph";
import { limiterMakeupDb } from "@/lib/playback/replayGain";

const ORIGIN = "https://kinora.example";

function audioWith(change: Partial<AudioSettings>): AudioSettings {
	return { ...DEFAULT_AUDIO_SETTINGS, ...change };
}

interface FakeNode {
	kind: string;
	size?: number;
	links: Array<{ to: FakeNode | string; output?: number; input?: number }>;
	disconnected: number;
	[param: string]: unknown;
}

// A fake audio context that records every node and connection.
function fakeContext(state = "running") {
	const nodes: FakeNode[] = [];
	const param = (value = 0) => ({ value });
	const make = (kind: string, params: Record<string, unknown> = {}) => {
		const node: FakeNode = {
			kind,
			links: [],
			disconnected: 0,
			...params,
			connect(to: FakeNode | string, output?: number, input?: number) {
				node.links.push({ to, output, input });
				return to;
			},
			disconnect() {
				node.disconnected += 1;
				node.links = [];
			},
		};
		nodes.push(node);
		return node;
	};
	const context = {
		state,
		destination: "speakers",
		resumed: 0,
		resume() {
			context.resumed += 1;
			context.state = "running";
			return Promise.resolve();
		},
		createMediaElementSource: () => make("source"),
		createGain: () => make("gain", { gain: param(1) }),
		createBiquadFilter: () =>
			make("biquad", {
				type: "",
				frequency: param(),
				gain: param(),
				Q: param(),
			}),
		createDynamicsCompressor: () =>
			make("compressor", {
				threshold: param(),
				knee: param(),
				ratio: param(),
				attack: param(),
				release: param(),
			}),
		createDelay: () => make("delay", { delayTime: param() }),
		createChannelSplitter: (size: number) => make("splitter", { size }),
		createChannelMerger: (size: number) => make("merger", { size }),
	};
	return { context, nodes };
}

function graphWith(context: ReturnType<typeof fakeContext>["context"]) {
	let made = 0;
	const graph = new VideoAudioGraph({
		createContext: () => {
			made += 1;
			return context as unknown as VideoAudioContextLike;
		},
		pageOrigin: () => ORIGIN,
	});
	return { graph, made: () => made };
}

function videoAt(url = `${ORIGIN}/api/v1/stream/1`): HTMLVideoElement {
	const video = document.createElement("video");
	video.setAttribute("src", url);
	return video;
}

// Applies a state, then lets the context start, as a click or play does in the player.
function applyRunning(
	graph: VideoAudioGraph,
	video: HTMLVideoElement,
	state: VideoAudioState,
) {
	graph.apply(video, state);
	graph.activate();
	return graph.apply(video, state);
}

function stateOf(change: Partial<VideoAudioState> = {}): VideoAudioState {
	return {
		audio: DEFAULT_AUDIO_SETTINGS,
		channels: 2,
		levelingDb: 0,
		volume: 0.8,
		muted: false,
		...change,
	};
}

// The main chain from the dialog peak filter to the speakers, in connection order.
function chainKinds(nodes: FakeNode[]): string[] {
	const start = nodes.find(
		(node) => node.kind === "biquad" && node.type === "peaking",
	);
	const kinds: string[] = [];
	let node: FakeNode | string | undefined = start;
	while (node && typeof node !== "string") {
		kinds.push(node.kind);
		node = node.links[0]?.to;
	}
	if (typeof node === "string") kinds.push(node);
	return kinds;
}

describe("channel matrix", () => {
	test("channel roles follow the browser decode order", () => {
		expect(channelRoles(1)).toEqual(["M"]);
		expect(channelRoles(6)).toEqual(["L", "R", "C", "LFE", "SL", "SR"]);
		expect(channelRoles(8)).toHaveLength(8);
	});

	test("defaults pass every channel through untouched", () => {
		const plan = channelMatrix(DEFAULT_AUDIO_SETTINGS, 6);
		expect(plan.inputs).toBe(6);
		expect(plan.outputs).toBe(6);
		plan.rows.forEach((row, output) =>
			row.forEach((gain, input) =>
				expect(gain).toBe(input === output ? 1 : 0),
			),
		);
	});

	test("clear dialog raises the center and lowers the others on 5.1", () => {
		const plan = channelMatrix(audioWith({ dialog: "medium" }), 6);
		expect(plan.rows[2][2]).toBeCloseTo(dbToGain(6), 6);
		expect(plan.rows[0][0]).toBeCloseTo(dbToGain(-2), 6);
		expect(plan.rows[3][3]).toBe(1);
		expect(dialogPeakDb(audioWith({ dialog: "medium" }), 6)).toBe(0);
	});

	test("clear dialog on stereo uses mid and side plus the peak filter", () => {
		const audio = audioWith({ dialog: "high" });
		const plan = channelMatrix(audio, 2);
		const mid = dbToGain(6);
		const side = dbToGain(-6);
		expect(plan.rows[0][0]).toBeCloseTo((mid + side) / 2, 6);
		expect(plan.rows[0][1]).toBeCloseTo((mid - side) / 2, 6);
		expect(dialogPeakDb(audio, 2)).toBe(4);
	});

	test("stereo downmix folds 5.1 at -3 dB and drops the LFE", () => {
		const plan = channelMatrix(audioWith({ downmix: "stereo" }), 6);
		expect(plan.outputs).toBe(2);
		expect(plan.rows[0]).toEqual([1, 0, MINUS_3_DB, 0, MINUS_3_DB, 0]);
		expect(plan.rows[1]).toEqual([0, 1, MINUS_3_DB, 0, 0, MINUS_3_DB]);
	});

	test("dialog stereo keeps the center at full level and halves the surrounds", () => {
		const plan = channelMatrix(audioWith({ downmix: "dialogStereo" }), 6);
		expect(plan.rows[0]).toEqual([1, 0, 1, 0, 0.5, 0]);
	});

	test("mono sends the same mix to both speakers", () => {
		const plan = channelMatrix(audioWith({ downmix: "mono" }), 2);
		expect(plan.rows[0]).toEqual(plan.rows[1]);
		expect(plan.rows[0][0]).toBeCloseTo(MINUS_3_DB, 6);
	});

	test("the mix stage leaves balance to its own stage", () => {
		const plan = channelMatrix(audioWith({ balance: 80 }), 2);
		expect(plan.rows).toEqual([
			[1, 0],
			[0, 1],
		]);
	});

	test("balance folds the lowered side into the other like a stereo panner", () => {
		const roles = channelRoles(2);
		expect(balanceMatrix(0, roles).rows).toEqual([
			[1, 0],
			[0, 1],
		]);
		const fullRight = balanceMatrix(100, roles).rows;
		expect(fullRight[0][0]).toBeCloseTo(0, 9);
		expect(fullRight[1][0]).toBeCloseTo(1, 9);
		expect(fullRight[1][1]).toBe(1);
		const halfLeft = balanceMatrix(-50, roles).rows;
		const angle = Math.PI / 4;
		expect(halfLeft[0]).toEqual([1, Math.cos(angle)]);
		expect(halfLeft[1][0]).toBe(0);
		expect(halfLeft[1][1]).toBeCloseTo(Math.sin(angle), 9);
		// The moved share and the kept share of the right channel keep its power.
		expect(halfLeft[0][1] ** 2 + halfLeft[1][1] ** 2).toBeCloseTo(1, 9);
	});

	test("balance moves only the front pair and leaves a mono source alone", () => {
		const surround = balanceMatrix(60, channelRoles(6)).rows;
		expect(surround[2]).toEqual([0, 0, 1, 0, 0, 0]);
		expect(surround[4]).toEqual([0, 0, 0, 0, 1, 0]);
		expect(surround[1][0]).toBeGreaterThan(0);
		expect(balanceMatrix(60, channelRoles(1)).rows).toEqual([[1]]);
	});

	test("after a downmix balance works on the folded left and right", () => {
		const audio = audioWith({ downmix: "stereo", balance: 40 });
		expect(mixOutputRoles(audio, 6)).toEqual(["L", "R"]);
		expect(mixOutputRoles(audioWith({}), 6)).toHaveLength(6);
	});
});

describe("audio option math", () => {
	test("equalizer filters run low shelf, peaks, high shelf", () => {
		const filters = eqFilters([3, 0, 0, 0, 0, 0, 0, 0, 0, -2]);
		expect(filters).toHaveLength(10);
		expect(filters[0]).toMatchObject({ type: "lowshelf", gain: 3 });
		expect(filters[5].type).toBe("peaking");
		expect(filters[9]).toMatchObject({ type: "highshelf", gain: -2 });
	});

	test("night makeup takes the browser's own compressor makeup back out", () => {
		const light = nightCompressor("light");
		expect(light.postGainDb).toBeCloseTo(4 - limiterMakeupDb(-24, 3), 6);
		expect(nightCompressor("off").ratio).toBe(1);
	});

	test("the limiter is neutral while nothing is processed", () => {
		expect(outputLimiter(false).ratio).toBe(1);
		expect(outputLimiter(true).threshold).toBe(-1);
	});

	test("web delay plays negative values at zero and caps the rest", () => {
		expect(webDelaySeconds(audioWith({ delayMs: -300 }))).toBe(0);
		expect(webDelaySeconds(audioWith({ delayMs: 250 }))).toBe(0.25);
		expect(webDelaySeconds(audioWith({ delayMs: 9000 }))).toBe(2);
	});

	test("only processing, a delay or a raising leveling gain needs the graph", () => {
		expect(needsAudioGraph(DEFAULT_AUDIO_SETTINGS, 0)).toBe(false);
		expect(needsAudioGraph(DEFAULT_AUDIO_SETTINGS, -4)).toBe(false);
		expect(needsAudioGraph(DEFAULT_AUDIO_SETTINGS, 3)).toBe(true);
		expect(needsAudioGraph(audioWith({ delayMs: 100 }), 0)).toBe(true);
		expect(needsAudioGraph(audioWith({ night: "light" }), 0)).toBe(true);
	});
});

describe("video audio graph", () => {
	test("defaults leave the element alone and make no context", () => {
		const { context, nodes } = fakeContext();
		const { graph, made } = graphWith(context);
		const video = videoAt();
		expect(graph.apply(video, stateOf())).toBe("element");
		graph.activate();
		expect(made()).toBe(0);
		expect(nodes).toHaveLength(0);
		expect(video.volume).toBeCloseTo(0.8, 6);
	});

	test("a lowering leveling gain uses the element volume", () => {
		const { context } = fakeContext();
		const { graph } = graphWith(context);
		const video = videoAt();
		graph.apply(video, stateOf({ levelingDb: -6, volume: 1 }));
		expect(video.volume).toBeCloseTo(dbToGain(-6), 3);
	});

	test("an option on builds the chain in stage order once the context runs", () => {
		const { context, nodes } = fakeContext("suspended");
		const { graph } = graphWith(context);
		const video = videoAt();
		const state = stateOf({ audio: audioWith({ night: "strong" }) });
		// The context is not running yet, so the element still plays on its own.
		expect(graph.apply(video, state)).toBe("element");
		graph.activate();
		expect(context.resumed).toBe(1);
		return Promise.resolve().then(() => {
			expect(graph.isProcessing(video)).toBe(true);
			// Dialog peak, equalizer, night compressor and makeup, leveling and boost, then
			// the balance matrix, the limiter, the delay and the volume.
			expect(chainKinds(nodes)).toEqual([
				"biquad",
				...Array(10).fill("biquad"),
				"compressor",
				"gain",
				"gain",
				"splitter",
				"gain",
				"merger",
				"compressor",
				"delay",
				"gain",
				"speakers",
			]);
			const source = nodes.find((node) => node.kind === "source")!;
			const mixSplitter = source.links[0].to as FakeNode;
			expect(mixSplitter.kind).toBe("splitter");
			expect(mixSplitter.size).toBe(2);
			// One gain per input and output pair, from the splitter into the merger.
			expect(mixSplitter.links).toHaveLength(4);
			expect(video.volume).toBe(1);
			const night = nodes.filter((node) => node.kind === "compressor")[0];
			expect((night.ratio as { value: number }).value).toBe(6);
		});
	});

	test("balance gains sit between the leveling gain and the limiter", () => {
		const { context, nodes } = fakeContext();
		const { graph } = graphWith(context);
		const video = videoAt();
		applyRunning(
			graph,
			video,
			stateOf({ audio: audioWith({ balance: 100 }) }),
		);
		const splitters = nodes.filter((node) => node.kind === "splitter");
		expect(splitters).toHaveLength(2);
		const balanceSplitter = splitters[1];
		const feeding = nodes.find((node) =>
			node.links.some((link) => link.to === balanceSplitter),
		)!;
		expect(feeding.kind).toBe("gain");
		// Left to left is silent at full right, left to right carries it.
		const gainsOf = (input: number) =>
			balanceSplitter.links
				.filter((link) => link.output === input)
				.map((link) => link.to as FakeNode);
		const fromLeft = gainsOf(0);
		const toOutput = (gain: FakeNode) => gain.links[0].input;
		const leftToLeft = fromLeft.find((gain) => toOutput(gain) === 0)!;
		const leftToRight = fromLeft.find((gain) => toOutput(gain) === 1)!;
		expect((leftToLeft.gain as { value: number }).value).toBeCloseTo(0, 9);
		expect((leftToRight.gain as { value: number }).value).toBeCloseTo(1, 9);
		const merger = nodes.filter((node) => node.kind === "merger")[1];
		expect((merger.links[0].to as FakeNode).kind).toBe("compressor");
	});

	test("settings reach the nodes and the volume gain carries volume and mute", () => {
		const { context, nodes } = fakeContext();
		const { graph } = graphWith(context);
		const video = videoAt();
		const audio = audioWith({
			boost: 200,
			delayMs: 500,
			eq: { preset: "custom", bands: [6, 0, 0, 0, 0, 0, 0, 0, 0, 0] },
		});
		expect(applyRunning(graph, video, stateOf({ audio }))).toBe("graph");
		const delay = nodes.find((node) => node.kind === "delay")!;
		expect((delay.delayTime as { value: number }).value).toBe(0.5);
		const lowShelf = nodes.find(
			(node) => node.kind === "biquad" && node.type === "lowshelf",
		)!;
		expect((lowShelf.gain as { value: number }).value).toBe(6);
		const volumeNode = nodes.find(
			(node) =>
				node.kind === "gain" &&
				node.links.some((link) => link.to === "speakers"),
		)!;
		const volumeGain = volumeNode.gain as { value: number };
		expect(volumeGain.value).toBeCloseTo(
			0.8 * dbToGain(outputLimiter(true).postGainDb),
			6,
		);
		graph.apply(video, stateOf({ audio, muted: true }));
		expect(volumeGain.value).toBe(0);
	});

	test("a channel count change rebuilds the matrices", () => {
		const { context, nodes } = fakeContext();
		const { graph } = graphWith(context);
		const video = videoAt();
		const audio = audioWith({ downmix: "stereo" });
		applyRunning(graph, video, stateOf({ audio, channels: 2 }));
		const before = nodes.filter((node) => node.kind === "splitter");
		expect(before).toHaveLength(2);
		graph.apply(video, stateOf({ audio, channels: 6 }));
		const splitters = nodes.filter((node) => node.kind === "splitter");
		// Only the mix stage changes, since the downmix still puts out two channels.
		expect(splitters).toHaveLength(3);
		expect(before[0].disconnected).toBe(1);
		expect(splitters[2].size).toBe(6);
	});

	test("back at the defaults the source plays straight to the speakers", () => {
		const { context, nodes } = fakeContext();
		const { graph } = graphWith(context);
		const video = videoAt();
		applyRunning(
			graph,
			video,
			stateOf({ audio: audioWith({ night: "light" }) }),
		);
		expect(graph.apply(video, stateOf({ volume: 0.5 }))).toBe("element");
		expect(graph.isRouted(video)).toBe(true);
		expect(graph.isProcessing(video)).toBe(false);
		const source = nodes.find((node) => node.kind === "source")!;
		expect(source.links).toEqual([
			{ to: "speakers", output: undefined, input: undefined },
		]);
		for (const node of nodes)
			if (node.kind !== "source") expect(node.links).toEqual([]);
		expect(video.volume).toBeCloseTo(0.5, 6);
	});

	test("a lowering leveling gain and no delay keep the direct path", () => {
		const { context, nodes } = fakeContext();
		const { graph } = graphWith(context);
		const video = videoAt();
		applyRunning(
			graph,
			video,
			stateOf({ audio: audioWith({ boost: 150 }) }),
		);
		const state = stateOf({
			audio: audioWith({ leveling: true, delayMs: 0 }),
			levelingDb: -6,
			volume: 1,
		});
		expect(graph.apply(video, state)).toBe("element");
		const source = nodes.find((node) => node.kind === "source")!;
		expect(source.links[0].to).toBe("speakers");
		expect(video.volume).toBeCloseTo(dbToGain(-6), 3);
	});

	test("turning an option on again rebuilds the chain on the same source", () => {
		const { context, nodes } = fakeContext();
		const { graph } = graphWith(context);
		const video = videoAt();
		const on = stateOf({ audio: audioWith({ dialog: "medium" }) });
		applyRunning(graph, video, on);
		graph.apply(video, stateOf());
		expect(graph.apply(video, on)).toBe("graph");
		expect(nodes.filter((node) => node.kind === "source")).toHaveLength(1);
		const source = nodes.find((node) => node.kind === "source")!;
		expect(source.links).toHaveLength(1);
		expect((source.links[0].to as FakeNode).kind).toBe("splitter");
		const volumes = nodes.filter(
			(node) =>
				node.kind === "gain" &&
				node.links.some((link) => link.to === "speakers"),
		);
		expect(volumes).toHaveLength(1);
	});

	test("a source from another origin is never captured", () => {
		const { context, nodes } = fakeContext();
		const { graph } = graphWith(context);
		const video = videoAt("https://elsewhere.example/stream.mp4");
		graph.prepareSource(video, "https://elsewhere.example/stream.mp4");
		const state = stateOf({ audio: audioWith({ boost: 150 }) });
		expect(applyRunning(graph, video, state)).toBe("element");
		expect(nodes).toHaveLength(0);
	});

	test("a browser without Web Audio plays the element untouched", () => {
		const graph = new VideoAudioGraph({
			createContext: () => null,
			pageOrigin: () => ORIGIN,
		});
		const video = videoAt();
		const state = stateOf({ audio: audioWith({ balance: 30 }) });
		graph.apply(video, state);
		graph.activate();
		expect(graph.apply(video, state)).toBe("element");
		expect(video.volume).toBeCloseTo(0.8, 6);
	});
});

// A fake context with an output device of the given channels and, when asked, AudioWorklet.
function deviceContext(maxChannelCount: number, worklet: boolean) {
	const { context, nodes } = fakeContext();
	const destination: FakeNode = {
		kind: "speakers",
		links: [],
		disconnected: 0,
		maxChannelCount,
		channelCount: 2,
		channelCountMode: "max",
		channelInterpretation: "speakers",
	};
	const modules: string[] = [];
	const messages = new Map<FakeNode, unknown[]>();
	const full = Object.assign(context, {
		destination,
		...(worklet
			? {
					audioWorklet: {
						addModule: (url: string) => {
							modules.push(url);
							return Promise.resolve();
						},
					},
				}
			: {}),
	});
	const makeWorklet = () => {
		const before = nodes.length;
		const node = full.createGain() as FakeNode;
		nodes.splice(before, 1);
		node.kind = "worklet";
		delete node.gain;
		const received: unknown[] = [];
		messages.set(node, received);
		node.port = {
			postMessage: (message: unknown) => received.push(message),
		};
		nodes.push(node);
		return node;
	};
	const graph = new VideoAudioGraph({
		createContext: () => full as unknown as VideoAudioContextLike,
		pageOrigin: () => ORIGIN,
		createWorkletNode: worklet ? () => makeWorklet() as never : null,
	});
	return { context: full, nodes, destination, modules, messages, graph };
}

// Lets the worklet module finish loading and the chain move onto it.
async function settle() {
	for (let step = 0; step < 4; step++) await Promise.resolve();
}

// Nodes still wired into the graph, the ones with an outgoing connection.
function wired(nodes: FakeNode[], kind: string): FakeNode[] {
	return nodes.filter((node) => node.kind === kind && node.links.length > 0);
}

describe("channels through the graph", () => {
	test("5.1 on a 5.1 device keeps every channel through the linked worklet", async () => {
		const { nodes, destination, modules, messages, graph } = deviceContext(
			6,
			true,
		);
		const video = videoAt();
		const state = stateOf({
			channels: 6,
			audio: audioWith({ night: "strong", boost: 150 }),
		});
		applyRunning(graph, video, state);
		await settle();
		expect(graph.isLinked(video)).toBe(true);
		expect(modules).toEqual([DYNAMICS_WORKLET_URL]);
		// A second gesture does not load the module again.
		graph.activate();
		await settle();
		expect(modules).toHaveLength(1);

		const worklets = wired(nodes, "worklet");
		expect(worklets).toHaveLength(2);
		expect(wired(nodes, "compressor")).toHaveLength(0);
		const merger = wired(nodes, "merger")[0];
		expect(merger.size).toBe(6);
		for (const kind of ["biquad", "worklet", "delay"])
			for (const node of wired(nodes, kind)) {
				expect(node.channelCount).toBe(6);
				expect(node.channelCountMode).toBe("explicit");
				expect(node.channelInterpretation).toBe("discrete");
			}
		expect(destination.channelCount).toBe(6);
		expect(destination.channelCountMode).toBe("explicit");
		expect(destination.channelInterpretation).toBe("discrete");

		const [night, limiter] = worklets.map((node) => messages.get(node)!);
		expect(night.at(-1)).toEqual(nightDynamics("strong"));
		expect(limiter.at(-1)).toEqual(limiterDynamics(true));
		expect((limiter.at(-1) as { ceilingDb: number }).ceilingDb).toBe(-1);
		// The worklet adds the makeup itself, so the gain after it stays at one.
		const nightGain = worklets[0].links[0].to as FakeNode;
		expect((nightGain.gain as { value: number }).value).toBe(1);
	});

	test("automatic folds to stereo only on a two channel device", async () => {
		const { nodes, destination, graph } = deviceContext(2, true);
		const video = videoAt();
		applyRunning(
			graph,
			video,
			stateOf({ channels: 6, audio: audioWith({ night: "light" }) }),
		);
		await settle();
		expect(wired(nodes, "merger")[0].size).toBe(2);
		expect(destination.channelCount).toBe(2);
		for (const node of wired(nodes, "worklet"))
			expect(node.channelCount).toBe(2);
	});

	test("7.1 on a 5.1 device folds the back channels into the sides", async () => {
		const { nodes, destination, graph } = deviceContext(6, true);
		const video = videoAt();
		applyRunning(
			graph,
			video,
			stateOf({ channels: 8, audio: audioWith({ dialog: "low" }) }),
		);
		await settle();
		expect(wired(nodes, "merger")[0].size).toBe(6);
		expect(destination.channelCount).toBe(6);
		const plan = channelMatrix(audioWith({}), 8, 6);
		expect(plan.outputs).toBe(6);
		// Back left joins side left at -3 dB.
		expect(plan.rows[4][4]).toBeCloseTo(MINUS_3_DB, 9);
		expect(plan.rows[4][6]).toBe(1);
		expect(mixOutputRoles(audioWith({}), 8, 6)).toEqual(channelRoles(6));
	});

	test("without AudioWorklet the browser's compressors run on stereo", async () => {
		const { nodes, destination, graph } = deviceContext(6, false);
		const video = videoAt();
		applyRunning(
			graph,
			video,
			stateOf({ channels: 6, audio: audioWith({ night: "light" }) }),
		);
		await settle();
		expect(graph.isLinked(video)).toBe(false);
		expect(wired(nodes, "compressor")).toHaveLength(2);
		expect(wired(nodes, "merger")[0].size).toBe(2);
		expect(destination.channelCount).toBe(2);
		for (const node of wired(nodes, "compressor"))
			expect(node.channelCount).toBe(2);
	});

	test("a chain built while the module loads moves onto the worklet", async () => {
		const { nodes, graph } = deviceContext(6, true);
		const video = videoAt();
		applyRunning(
			graph,
			video,
			stateOf({ channels: 6, audio: audioWith({ night: "light" }) }),
		);
		// The module has not answered yet, so the first chain is the stereo fallback.
		expect(graph.isLinked(video)).toBe(false);
		await settle();
		expect(graph.isLinked(video)).toBe(true);
		expect(wired(nodes, "compressor")).toHaveLength(0);
		expect(wired(nodes, "source")).toHaveLength(1);
	});

	test("the bypass keeps the source's channels on the speakers", async () => {
		const { nodes, destination, graph } = deviceContext(6, true);
		const video = videoAt();
		applyRunning(
			graph,
			video,
			stateOf({ channels: 6, audio: audioWith({ balance: 20 }) }),
		);
		await settle();
		graph.apply(video, stateOf({ channels: 6 }));
		const source = nodes.find((node) => node.kind === "source")!;
		expect(source.links).toEqual([
			{ to: destination, output: undefined, input: undefined },
		]);
		expect(destination.channelCount).toBe(6);
		expect(destination.channelInterpretation).toBe("speakers");
		for (const node of nodes)
			if (node.kind !== "source") expect(node.links).toEqual([]);
	});

	test("a mono source still plays on both sides", async () => {
		const { destination, graph } = deviceContext(6, true);
		const video = videoAt();
		applyRunning(
			graph,
			video,
			stateOf({ channels: 1, audio: audioWith({ night: "light" }) }),
		);
		await settle();
		expect(destination.channelCount).toBe(2);
		expect(destination.channelInterpretation).toBe("speakers");
	});
});
