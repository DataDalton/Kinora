import type { AudioSettings } from "../api/playerSettings";
import {
	balanceMatrix,
	channelMatrix,
	DIALOG_PEAK_HZ,
	DIALOG_PEAK_Q,
	dbToGain,
	dialogPeakDb,
	eqFilters,
	limiterDynamics,
	loudnessGainDb,
	MAX_GRAPH_CHANNELS,
	mixOutputRoles,
	needsAudioGraph,
	nightCompressor,
	nightDynamics,
	outputLimiter,
	webDelaySeconds,
	type ChannelMatrix,
	type CompressorSpec,
	type DynamicsSettings,
} from "./audioProcessing";
import { isAudioProcessingOn } from "../api/playerSettings";
import { gainedVolume, gainFactor } from "./replayGain";
import { isSameOriginSource, type GainRoute } from "./gainGraph";

// Plays the video element through Web Audio for the audio options: clear dialog, night
// mode, leveling, equalizer, boost, downmix, balance and delay. The chain runs in the same
// stage order as the TV and the server:
//
//   element source -> dialog and downmix matrix -> dialog peak -> 10 band equalizer
//   -> night compressor -> night makeup -> leveling and boost -> balance matrix -> limiter
//   -> delay -> volume -> speakers
//
// Each matrix is a splitter, one gain per input and output pair, and a merger.
//
// Every channel the output device takes is kept. The night compressor and the limiter run in
// an AudioWorklet with one gain reduction linked across all channels, since the browser's own
// compressor carries two channels at most. Every node works on the channels the first stage
// puts out, set explicitly so nothing is mixed down on the way, and the speakers are set to
// the same count. Where AudioWorklet is missing, the browser's compressors run instead and
// the first stage folds to stereo.
//
// Nothing is captured while the options are at their defaults, so the element plays as it
// would without this graph. Like the music graph, the element is captured only once the
// audio context runs and only while it plays a source of the page's own origin. A captured
// element cannot be released, so going back to the defaults connects its source straight to
// the speakers and takes every processing node out of the path, and turning an option on
// builds the chain again. Where Web Audio is missing or fails the element plays untouched.

interface ParamLike {
	value: number;
}

export interface AudioNodeLike {
	connect(destination: unknown, output?: number, input?: number): unknown;
	disconnect(): void;
	channelCount?: number;
	channelCountMode?: string;
	channelInterpretation?: string;
}

export interface GainNodeLike extends AudioNodeLike {
	gain: ParamLike;
}

export interface BiquadNodeLike extends AudioNodeLike {
	type: string;
	frequency: ParamLike;
	gain: ParamLike;
	Q: ParamLike;
}

export interface CompressorNodeLike extends AudioNodeLike {
	threshold: ParamLike;
	knee: ParamLike;
	ratio: ParamLike;
	attack: ParamLike;
	release: ParamLike;
}

export interface DelayNodeLike extends AudioNodeLike {
	delayTime: ParamLike;
}

export interface WorkletNodeLike extends AudioNodeLike {
	port: { postMessage(message: unknown): void };
}

export interface DestinationLike {
	maxChannelCount: number;
	channelCount: number;
	channelCountMode: string;
	channelInterpretation: string;
}

export interface VideoAudioContextLike {
	state: string;
	destination: DestinationLike;
	audioWorklet?: { addModule(url: string): Promise<void> };
	resume(): Promise<void>;
	createMediaElementSource(element: HTMLMediaElement): AudioNodeLike;
	createGain(): GainNodeLike;
	createBiquadFilter(): BiquadNodeLike;
	createDynamicsCompressor(): CompressorNodeLike;
	createDelay(maxDelayTime: number): DelayNodeLike;
	createChannelSplitter(outputs: number): AudioNodeLike;
	createChannelMerger(inputs: number): AudioNodeLike;
}

export interface WorkletNodeOptions {
	numberOfInputs: number;
	numberOfOutputs: number;
	channelCount: number;
	channelCountMode: string;
	channelInterpretation: string;
	processorOptions: { settings: DynamicsSettings };
}

// What the graph needs to know to play an element.
export interface VideoAudioState {
	audio: AudioSettings;
	// Decoded channels of the playing audio stream.
	channels: number;
	// Leveling gain in dB, zero when leveling is off or the loudness is unknown.
	levelingDb: number;
	volume: number;
	muted: boolean;
}

interface Matrix {
	splitter: AudioNodeLike;
	merger: AudioNodeLike;
	gains: GainNodeLike[][];
	inputs: number;
	outputs: number;
}

// A night compressor or limiter stage, the linked worklet or the browser's compressor.
type DynamicsStage =
	| { linked: true; node: WorkletNodeLike }
	| { linked: false; node: CompressorNodeLike };

// The processing nodes of a captured element, present while some option is on.
interface Chain {
	// True when both dynamics stages run in the worklet.
	linked: boolean;
	mix: Matrix | null;
	dialogPeak: BiquadNodeLike;
	eq: BiquadNodeLike[];
	night: DynamicsStage;
	nightGain: GainNodeLike;
	loudness: GainNodeLike;
	balance: Matrix | null;
	limiter: DynamicsStage;
	delay: DelayNodeLike;
	volume: GainNodeLike;
}

export interface VideoAudioGraphOptions {
	createContext?: () => VideoAudioContextLike | null;
	pageOrigin?: () => string | null;
	// Makes an AudioWorkletNode. Null where the browser has none.
	createWorkletNode?:
		| ((
				context: VideoAudioContextLike,
				name: string,
				options: WorkletNodeOptions,
		  ) => WorkletNodeLike)
		| null;
}

// The worklet module, served from the app's own origin.
export const DYNAMICS_WORKLET_URL = "/worklets/kinoraDynamics.js";
export const DYNAMICS_PROCESSOR_NAME = "kinora-dynamics";

// Most channels the browser's own compressor carries.
const NATIVE_COMPRESSOR_CHANNELS = 2;

// Longest delay the delay node holds, a little past the longest setting.
const MAX_DELAY_SECONDS = 2.5;

type WorkletState = "none" | "loading" | "ready" | "missing";

function browserContext(): VideoAudioContextLike | null {
	if (typeof window === "undefined") return null;
	const Context =
		window.AudioContext ??
		(window as unknown as { webkitAudioContext?: typeof AudioContext })
			.webkitAudioContext;
	if (!Context) return null;
	try {
		return new Context() as unknown as VideoAudioContextLike;
	} catch {
		return null;
	}
}

function browserOrigin(): string | null {
	return typeof window === "undefined" ? null : window.location.origin;
}

function browserWorkletNode():
	| ((
			context: VideoAudioContextLike,
			name: string,
			options: WorkletNodeOptions,
	  ) => WorkletNodeLike)
	| null {
	if (typeof AudioWorkletNode === "undefined") return null;
	return (context, name, options) =>
		new AudioWorkletNode(
			context as unknown as BaseAudioContext,
			name,
			options as AudioWorkletNodeOptions,
		) as unknown as WorkletNodeLike;
}

function setCompressor(node: CompressorNodeLike, spec: CompressorSpec): void {
	node.threshold.value = spec.threshold;
	node.ratio.value = spec.ratio;
	node.knee.value = spec.knee;
	node.attack.value = spec.attack;
	node.release.value = spec.release;
}

// Sets a node to work on exactly the given channels, with no mixing up or down.
function shapeNode(node: AudioNodeLike, channels: number): void {
	try {
		node.channelCount = channels;
		node.channelCountMode = "explicit";
		node.channelInterpretation = "discrete";
	} catch {
		// A node that refuses the count keeps its own, which mixes as the browser does.
	}
}

function disconnectMatrix(matrix: Matrix | null): void {
	if (!matrix) return;
	matrix.splitter.disconnect();
	matrix.merger.disconnect();
	for (const row of matrix.gains) for (const gain of row) gain.disconnect();
}

export class VideoAudioGraph {
	private context: VideoAudioContextLike | null = null;
	private unavailable = false;
	private worklet: WorkletState = "none";
	private sources = new WeakMap<HTMLMediaElement, AudioNodeLike>();
	private chains = new WeakMap<HTMLMediaElement, Chain>();
	private states = new WeakMap<HTMLMediaElement, VideoAudioState>();
	private foreign = new WeakSet<HTMLMediaElement>();
	private elements = new Set<HTMLMediaElement>();
	private createContext: () => VideoAudioContextLike | null;
	private pageOrigin: () => string | null;
	private createWorkletNode:
		| ((
				context: VideoAudioContextLike,
				name: string,
				options: WorkletNodeOptions,
		  ) => WorkletNodeLike)
		| null;

	constructor(options: VideoAudioGraphOptions = {}) {
		this.createContext = options.createContext ?? browserContext;
		this.pageOrigin = options.pageOrigin ?? browserOrigin;
		this.createWorkletNode =
			options.createWorkletNode === undefined
				? browserWorkletNode()
				: options.createWorkletNode;
	}

	// Makes the audio context on a click, key press or play, and asks it to run. The
	// context is only made once some element needs the graph.
	activate(): void {
		const wanted = [...this.elements].some((element) => {
			const state = this.states.get(element);
			return (
				this.sources.has(element) ||
				(state !== undefined &&
					needsAudioGraph(state.audio, state.levelingDb))
			);
		});
		if (!wanted) return;
		if (!this.context && !this.unavailable) {
			this.context = this.createContext();
			if (!this.context) this.unavailable = true;
		}
		const context = this.context;
		if (!context) return;
		this.loadWorklet(context);
		if (context.state === "running") {
			this.reapply();
			return;
		}
		context.resume().then(
			() => this.reapply(),
			() => {},
		);
	}

	// Notes the source an element is about to load, like MusicGainGraph.prepareSource.
	prepareSource(element: HTMLMediaElement, url: string): void {
		if (isSameOriginSource(url, this.pageOrigin())) {
			this.foreign.delete(element);
			if (this.sources.has(element))
				element.removeAttribute("crossorigin");
			return;
		}
		this.foreign.add(element);
		if (this.sources.has(element)) element.crossOrigin = "anonymous";
	}

	// Applies the settings and volume to an element. Answers where they went, the processing
	// chain or the element itself, which a captured element reaches through a direct path.
	apply(element: HTMLMediaElement, state: VideoAudioState): GainRoute {
		this.elements.add(element);
		this.states.set(element, state);
		const chain = needsAudioGraph(state.audio, state.levelingDb)
			? this.chainFor(element)
			: null;
		if (!chain) {
			this.bypass(element, state.channels);
			// Only a lowering leveling gain reaches the element volume.
			element.volume = gainedVolume(
				state.volume,
				gainFactor(Math.min(state.levelingDb, 0)),
			);
			element.muted = state.muted;
			return "element";
		}
		this.configure(chain, element, state);
		element.volume = 1;
		element.muted = false;
		return "graph";
	}

	// Whether the element was captured into Web Audio, with or without processing.
	isRouted(element: HTMLMediaElement): boolean {
		return this.sources.has(element);
	}

	// Whether the element's sound runs through the processing nodes.
	isProcessing(element: HTMLMediaElement): boolean {
		return this.chains.has(element);
	}

	// Whether the element's compressor and limiter run in the linked worklet.
	isLinked(element: HTMLMediaElement): boolean {
		return this.chains.get(element)?.linked === true;
	}

	// Loads the worklet module once per audio context. Chains built while it loads use the
	// browser's compressors and move to the worklet once it is ready.
	private loadWorklet(context: VideoAudioContextLike): void {
		if (this.worklet !== "none") return;
		if (!context.audioWorklet || !this.createWorkletNode) {
			this.worklet = "missing";
			return;
		}
		this.worklet = "loading";
		let loading: Promise<void>;
		try {
			loading = context.audioWorklet.addModule(DYNAMICS_WORKLET_URL);
		} catch {
			this.worklet = "missing";
			return;
		}
		loading.then(
			() => {
				this.worklet = "ready";
				this.moveToWorklet();
			},
			() => {
				this.worklet = "missing";
			},
		);
	}

	// Rebuilds the chains made with the browser's compressors on the worklet.
	private moveToWorklet(): void {
		for (const element of this.elements) {
			const chain = this.chains.get(element);
			const state = this.states.get(element);
			if (!chain || chain.linked || !state) continue;
			this.bypass(element, state.channels);
			this.apply(element, state);
		}
	}

	private reapply(): void {
		for (const element of this.elements) {
			const state = this.states.get(element);
			if (state) this.apply(element, state);
		}
	}

	// Channels the output device takes, within what the graph carries.
	private deviceChannels(context: VideoAudioContextLike): number {
		const most = context.destination.maxChannelCount;
		return Math.max(
			1,
			Math.min(
				Number.isFinite(most) && most > 0 ? most : 2,
				MAX_GRAPH_CHANNELS,
			),
		);
	}

	// Sets the speakers to the channels arriving, at least two so mono plays on both sides.
	private shapeDestination(
		context: VideoAudioContextLike,
		channels: number,
		interpretation: "discrete" | "speakers",
	): void {
		const device = this.deviceChannels(context);
		const destination = context.destination;
		try {
			destination.channelCount = Math.min(device, Math.max(channels, 2));
			destination.channelCountMode = "explicit";
			destination.channelInterpretation =
				channels >= 2 ? interpretation : "speakers";
		} catch {
			// The speakers keep their own count, which the browser mixes to.
		}
	}

	// Takes the processing nodes of a captured element out of the path and plays its
	// source straight to the speakers.
	private bypass(element: HTMLMediaElement, channels: number): void {
		const chain = this.chains.get(element);
		const source = this.sources.get(element);
		if (!chain || !source || !this.context) return;
		this.chains.delete(element);
		source.disconnect();
		disconnectMatrix(chain.mix);
		disconnectMatrix(chain.balance);
		for (const node of [
			chain.dialogPeak,
			...chain.eq,
			chain.night.node,
			chain.nightGain,
			chain.loudness,
			chain.limiter.node,
			chain.delay,
			chain.volume,
		])
			node.disconnect();
		this.shapeDestination(this.context, channels, "speakers");
		source.connect(this.context.destination);
	}

	private configure(
		chain: Chain,
		element: HTMLMediaElement,
		state: VideoAudioState,
	): void {
		const { audio } = state;
		const source = this.sources.get(element);
		const context = this.context;
		if (!source || !context) return;
		const processing = isAudioProcessingOn(audio) || state.levelingDb > 0;
		const device = this.deviceChannels(context);
		const most = chain.linked
			? device
			: Math.min(device, NATIVE_COMPRESSOR_CHANNELS);
		const mix = channelMatrix(audio, state.channels, most);
		chain.mix = this.setMatrix(chain.mix, mix, source, chain.dialogPeak);
		const working = mix.outputs;
		for (const node of [
			chain.dialogPeak,
			...chain.eq,
			chain.night.node,
			chain.nightGain,
			chain.loudness,
			chain.limiter.node,
			chain.delay,
			chain.volume,
		])
			shapeNode(node, working);
		this.shapeDestination(context, working, "discrete");

		chain.dialogPeak.gain.value = dialogPeakDb(audio, state.channels);
		eqFilters(audio.eq.bands).forEach((spec, index) => {
			chain.eq[index].gain.value = spec.gain;
		});

		let limiterPostDb = 0;
		if (chain.night.linked && chain.limiter.linked) {
			// The worklet adds the contract's makeup itself and its limiter adds none.
			chain.night.node.port.postMessage(nightDynamics(audio.night));
			chain.nightGain.gain.value = 1;
			chain.limiter.node.port.postMessage(limiterDynamics(processing));
		} else if (!chain.night.linked && !chain.limiter.linked) {
			const night = nightCompressor(audio.night);
			setCompressor(chain.night.node, night);
			chain.nightGain.gain.value = dbToGain(night.postGainDb);
			const limiter = outputLimiter(processing);
			setCompressor(chain.limiter.node, limiter);
			limiterPostDb = limiter.postGainDb;
		}
		chain.loudness.gain.value = dbToGain(
			loudnessGainDb(audio, state.levelingDb),
		);
		chain.balance = this.setMatrix(
			chain.balance,
			balanceMatrix(
				audio.balance,
				mixOutputRoles(audio, state.channels, most),
			),
			chain.loudness,
			chain.limiter.node,
		);
		chain.delay.delayTime.value = webDelaySeconds(audio);

		const level = Math.min(Math.max(state.volume, 0), 1);
		chain.volume.gain.value = state.muted
			? 0
			: level * dbToGain(limiterPostDb);
	}

	// Builds a matrix stage between two nodes for the plan's channel counts, again when they
	// change, and sets its gains.
	private setMatrix(
		existing: Matrix | null,
		plan: ChannelMatrix,
		from: AudioNodeLike,
		to: AudioNodeLike,
	): Matrix | null {
		const context = this.context;
		if (!context) return existing;
		let matrix = existing;
		if (
			!matrix ||
			matrix.inputs !== plan.inputs ||
			matrix.outputs !== plan.outputs
		) {
			from.disconnect();
			disconnectMatrix(matrix);
			const splitter = context.createChannelSplitter(plan.inputs);
			const merger = context.createChannelMerger(plan.outputs);
			const gains = plan.rows.map((_, output) =>
				Array.from({ length: plan.inputs }, (__, input) => {
					const gain = context.createGain();
					splitter.connect(gain, input);
					gain.connect(merger, 0, output);
					return gain;
				}),
			);
			from.connect(splitter);
			merger.connect(to);
			matrix = {
				splitter,
				merger,
				gains,
				inputs: plan.inputs,
				outputs: plan.outputs,
			};
		}
		const built = matrix;
		plan.rows.forEach((row, output) =>
			row.forEach((value, input) => {
				built.gains[output][input].gain.value = value;
			}),
		);
		return built;
	}

	// The source of an element, captured on first need while the context runs.
	private sourceFor(element: HTMLMediaElement): AudioNodeLike | null {
		const existing = this.sources.get(element);
		if (existing) return existing;
		const context = this.context;
		if (!context || context.state !== "running") return null;
		if (this.foreign.has(element)) return null;
		if (
			!isSameOriginSource(
				element.currentSrc || element.getAttribute("src"),
				this.pageOrigin(),
			)
		)
			return null;
		try {
			const source = context.createMediaElementSource(element);
			this.sources.set(element, source);
			return source;
		} catch {
			return null;
		}
	}

	// A pair of dynamics stages, in the worklet once it is loaded and otherwise the browser's
	// compressors.
	private dynamicsStages(
		context: VideoAudioContextLike,
	): [DynamicsStage, DynamicsStage] {
		const make = this.createWorkletNode;
		if (this.worklet === "ready" && make) {
			try {
				const node = () =>
					make(context, DYNAMICS_PROCESSOR_NAME, {
						numberOfInputs: 1,
						numberOfOutputs: 1,
						channelCount: NATIVE_COMPRESSOR_CHANNELS,
						channelCountMode: "explicit",
						channelInterpretation: "discrete",
						processorOptions: { settings: nightDynamics("off") },
					});
				return [
					{ linked: true, node: node() },
					{ linked: true, node: node() },
				];
			} catch {
				this.worklet = "missing";
			}
		}
		return [
			{ linked: false, node: context.createDynamicsCompressor() },
			{ linked: false, node: context.createDynamicsCompressor() },
		];
	}

	// The processing chain of an element, built on its captured source when missing. The
	// matrix stages are added by configure, once the channel counts are known.
	private chainFor(element: HTMLMediaElement): Chain | null {
		const existing = this.chains.get(element);
		if (existing) return existing;
		const context = this.context;
		const source = this.sourceFor(element);
		if (!context || !source) return null;
		try {
			const dialogPeak = context.createBiquadFilter();
			dialogPeak.type = "peaking";
			dialogPeak.frequency.value = DIALOG_PEAK_HZ;
			dialogPeak.Q.value = DIALOG_PEAK_Q;
			dialogPeak.gain.value = 0;
			const eq = eqFilters([]).map((spec) => {
				const filter = context.createBiquadFilter();
				filter.type = spec.type;
				filter.frequency.value = spec.frequency;
				filter.Q.value = spec.Q;
				filter.gain.value = 0;
				return filter;
			});
			const [night, limiter] = this.dynamicsStages(context);
			const nightGain = context.createGain();
			const loudness = context.createGain();
			const delay = context.createDelay(MAX_DELAY_SECONDS);
			const volume = context.createGain();
			let previous: AudioNodeLike = dialogPeak;
			for (const node of [...eq, night.node, nightGain, loudness]) {
				previous.connect(node);
				previous = node;
			}
			limiter.node.connect(delay);
			delay.connect(volume);
			volume.connect(context.destination);
			// The direct path of a bypassed source is replaced by the chain.
			source.disconnect();
			const chain: Chain = {
				linked: night.linked && limiter.linked,
				mix: null,
				dialogPeak,
				eq,
				night,
				nightGain,
				loudness,
				balance: null,
				limiter,
				delay,
				volume,
			};
			this.chains.set(element, chain);
			return chain;
		} catch {
			// The captured source still reaches the speakers directly.
			try {
				source.disconnect();
				source.connect(context.destination);
			} catch {
				// Nothing more to try.
			}
			return null;
		}
	}
}
