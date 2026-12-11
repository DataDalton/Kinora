import {
	gainedVolume,
	gainFactor,
	LIMITER_ATTACK_SECONDS,
	LIMITER_KNEE_DB,
	LIMITER_RATIO,
	LIMITER_RELEASE_SECONDS,
	limiterMakeupDb,
	limiterThresholdDb,
	type GainPlan,
} from "./replayGain";

// Plays the music player's audio elements through Web Audio, so ReplayGain can raise quiet
// tracks above the element's full volume. Each element gets one chain:
//
//   element source -> ReplayGain gain -> limiter -> volume gain -> speakers
//
// The limiter is a DynamicsCompressorNode set as a brick-wall limiter at the track's true
// peak after its gain. The volume gain carries the listener's volume and mute, and takes
// back the level the compressor adds on its own. An element is captured once and stays in
// the graph, since a media element can feed only one source node for its whole life.
//
// Until the audio context runs, after the first click, key press or play, and wherever Web
// Audio is missing or fails, the element volume carries the gain instead, capped at full
// volume. A source on another origin would play silent through Web Audio without CORS, so an
// element is only captured while it plays a source of the page's own origin.

interface ParamLike {
	value: number;
}

interface NodeLike {
	connect(destination: unknown): unknown;
}

export interface GainNodeLike extends NodeLike {
	gain: ParamLike;
}

export interface CompressorNodeLike extends NodeLike {
	threshold: ParamLike;
	knee: ParamLike;
	ratio: ParamLike;
	attack: ParamLike;
	release: ParamLike;
}

export interface AudioContextLike {
	state: string;
	destination: unknown;
	resume(): Promise<void>;
	createMediaElementSource(element: HTMLMediaElement): NodeLike;
	createGain(): GainNodeLike;
	createDynamicsCompressor(): CompressorNodeLike;
}

interface Chain {
	replayGain: GainNodeLike;
	limiter: CompressorNodeLike;
	volume: GainNodeLike;
}

interface ElementSettings {
	plan: GainPlan;
	volume: number;
	muted: boolean;
}

export type GainRoute = "graph" | "element";

export interface GainGraphOptions {
	// Makes the audio context. Answers null where Web Audio is missing.
	createContext?: () => AudioContextLike | null;
	// The page's origin, for telling which sources may be captured.
	pageOrigin?: () => string | null;
}

function browserContext(): AudioContextLike | null {
	if (typeof window === "undefined") return null;
	const Context =
		window.AudioContext ??
		(window as unknown as { webkitAudioContext?: typeof AudioContext })
			.webkitAudioContext;
	if (!Context) return null;
	try {
		return new Context() as unknown as AudioContextLike;
	} catch {
		return null;
	}
}

function browserOrigin(): string | null {
	return typeof window === "undefined" ? null : window.location.origin;
}

// Whether a source address belongs to the page's own origin. Relative, blob and media
// source addresses do. An empty address does too, since nothing plays from it yet.
export function isSameOriginSource(
	url: string | null | undefined,
	pageOrigin: string | null,
): boolean {
	if (!url) return true;
	if (url.startsWith("blob:") || url.startsWith("mediasource:")) return true;
	if (!pageOrigin) return false;
	try {
		return new URL(url, pageOrigin).origin === pageOrigin;
	} catch {
		return false;
	}
}

export class MusicGainGraph {
	private context: AudioContextLike | null = null;
	// Set once making the context failed, so it is not tried again.
	private unavailable = false;
	private chains = new WeakMap<HTMLMediaElement, Chain>();
	private settings = new WeakMap<HTMLMediaElement, ElementSettings>();
	// Elements whose current source is on another origin.
	private foreign = new WeakSet<HTMLMediaElement>();
	private elements = new Set<HTMLMediaElement>();
	private createContext: () => AudioContextLike | null;
	private pageOrigin: () => string | null;

	constructor(options: GainGraphOptions = {}) {
		this.createContext = options.createContext ?? browserContext;
		this.pageOrigin = options.pageOrigin ?? browserOrigin;
	}

	// Makes the audio context when there is none and asks it to run. Called on a click, key
	// press or play, when browsers let audio start. Once it runs, every element moves to the
	// graph.
	activate(): void {
		if (!this.context && !this.unavailable) {
			this.context = this.createContext();
			if (!this.context) this.unavailable = true;
		}
		const context = this.context;
		if (!context) return;
		if (context.state === "running") {
			this.reapply();
			return;
		}
		context.resume().then(
			() => this.reapply(),
			() => {},
		);
	}

	// Notes the source an element is about to load. Call before setting its src. An element
	// already in the graph asks for CORS on a source of another origin, since it can no
	// longer play outside the graph.
	prepareSource(element: HTMLMediaElement, url: string): void {
		const sameOrigin = isSameOriginSource(url, this.pageOrigin());
		if (sameOrigin) {
			this.foreign.delete(element);
			if (this.chains.has(element))
				element.removeAttribute("crossorigin");
			return;
		}
		this.foreign.add(element);
		if (this.chains.has(element)) element.crossOrigin = "anonymous";
	}

	// Applies a track's gain and the listener's volume to an element. Answers where the gain
	// went, the graph or the element volume.
	apply(
		element: HTMLMediaElement,
		plan: GainPlan,
		volume: number,
		muted: boolean,
	): GainRoute {
		this.elements.add(element);
		this.settings.set(element, { plan, volume, muted });
		const chain = this.chainFor(element);
		if (!chain) {
			element.volume = gainedVolume(volume, gainFactor(plan.gainDb));
			element.muted = muted;
			return "element";
		}
		const threshold = limiterThresholdDb(plan);
		chain.replayGain.gain.value = gainFactor(plan.gainDb);
		chain.limiter.threshold.value = threshold;
		const level = Math.min(Math.max(volume, 0), 1);
		chain.volume.gain.value = muted
			? 0
			: level * gainFactor(-limiterMakeupDb(threshold));
		element.volume = 1;
		element.muted = false;
		return "graph";
	}

	// Whether an element plays through the graph.
	isRouted(element: HTMLMediaElement): boolean {
		return this.chains.has(element);
	}

	private reapply(): void {
		for (const element of this.elements) {
			const settings = this.settings.get(element);
			if (settings)
				this.apply(
					element,
					settings.plan,
					settings.volume,
					settings.muted,
				);
		}
	}

	// The element's chain, made on first use while the context runs. Null while the element
	// must play outside the graph.
	private chainFor(element: HTMLMediaElement): Chain | null {
		const existing = this.chains.get(element);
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
		let source: NodeLike | null = null;
		try {
			source = context.createMediaElementSource(element);
			const replayGain = context.createGain();
			const limiter = context.createDynamicsCompressor();
			const volume = context.createGain();
			limiter.knee.value = LIMITER_KNEE_DB;
			limiter.ratio.value = LIMITER_RATIO;
			limiter.attack.value = LIMITER_ATTACK_SECONDS;
			limiter.release.value = LIMITER_RELEASE_SECONDS;
			source.connect(replayGain);
			replayGain.connect(limiter);
			limiter.connect(volume);
			volume.connect(context.destination);
			const chain = { replayGain, limiter, volume };
			this.chains.set(element, chain);
			return chain;
		} catch {
			// The element may already feed another context, or the browser refused. A source
			// made before the failure still reaches the speakers directly, so the element is
			// never left silent.
			if (source) {
				try {
					source.connect(context.destination);
				} catch {
					// Nothing more to try.
				}
			}
			return null;
		}
	}
}
