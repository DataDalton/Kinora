// jsdom has no media playback. These stubs give media elements a settable position, a
// paused flag and play and pause methods that fire the matching events.
type StubbedMedia = HTMLMediaElement & {
	stubTime?: number;
	stubPaused?: boolean;
};

export function stubMediaElements() {
	Object.defineProperty(HTMLMediaElement.prototype, "currentTime", {
		configurable: true,
		get(this: StubbedMedia) {
			return this.stubTime ?? 0;
		},
		set(this: StubbedMedia, value: number) {
			this.stubTime = value;
		},
	});
	Object.defineProperty(HTMLMediaElement.prototype, "paused", {
		configurable: true,
		get(this: StubbedMedia) {
			return this.stubPaused ?? true;
		},
	});
	Object.defineProperty(HTMLMediaElement.prototype, "play", {
		configurable: true,
		writable: true,
		value(this: StubbedMedia) {
			this.stubPaused = false;
			this.dispatchEvent(new Event("play"));
			return Promise.resolve();
		},
	});
	Object.defineProperty(HTMLMediaElement.prototype, "pause", {
		configurable: true,
		writable: true,
		value(this: StubbedMedia) {
			if (this.stubPaused === false) {
				this.stubPaused = true;
				this.dispatchEvent(new Event("pause"));
			}
		},
	});
	Object.defineProperty(HTMLMediaElement.prototype, "load", {
		configurable: true,
		writable: true,
		value() {},
	});
}
