import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

// jsdom has no layout, so it leaves out scrollIntoView. The dropdown calls it to keep the
// highlighted option in view.
if (!Element.prototype.scrollIntoView) {
	Element.prototype.scrollIntoView = () => {};
}

// jsdom has no layout, so it leaves out ResizeObserver. Text areas that size to their
// content watch their own width with it.
if (!globalThis.ResizeObserver) {
	globalThis.ResizeObserver = class {
		observe() {}
		unobserve() {}
		disconnect() {}
	};
}

// Unmounts every rendered tree between tests so portals and listeners do not leak.
afterEach(() => {
	cleanup();
});
