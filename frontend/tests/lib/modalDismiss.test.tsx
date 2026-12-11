import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { useModalDismiss } from "@/hooks/useModalDismiss";

function Popup({ busy, onClose }: { busy: boolean; onClose: () => void }) {
	useModalDismiss({ onClose, disabled: busy });
	return <div role="dialog">{busy ? "Saving" : "Saved"}</div>;
}

// Renders outside act, the way an update from a finished request reaches the page, so the
// commit and the effects after it run as separate tasks.
describe("popup dismissal", () => {
	let container: HTMLDivElement;
	let root: Root;
	const actEnvironment = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean };
	let previous: boolean | undefined;

	beforeEach(() => {
		previous = actEnvironment.IS_REACT_ACT_ENVIRONMENT;
		actEnvironment.IS_REACT_ACT_ENVIRONMENT = false;
		container = document.createElement("div");
		document.body.appendChild(container);
		root = createRoot(container);
	});

	afterEach(() => {
		root.unmount();
		container.remove();
		actEnvironment.IS_REACT_ACT_ENVIRONMENT = previous;
	});

	function shown(text: string): Promise<void> {
		return new Promise((resolve) => {
			if (container.textContent === text) return resolve();
			const observer = new MutationObserver(() => {
				if (container.textContent === text) {
					observer.disconnect();
					resolve();
				}
			});
			observer.observe(container, {
				childList: true,
				subtree: true,
				characterData: true,
			});
		});
	}

	test("Escape closes a popup as soon as it shows that its save finished", async () => {
		const onClose = vi.fn();
		root.render(<Popup busy onClose={onClose} />);
		await shown("Saving");
		await new Promise((resolve) => setTimeout(resolve, 20));
		document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
		expect(onClose).not.toHaveBeenCalled();

		root.render(<Popup busy={false} onClose={onClose} />);
		// Pressed in the same task the new text appears in, before effects after paint run.
		await shown("Saved");
		document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
		expect(onClose).toHaveBeenCalledTimes(1);
	});
});
