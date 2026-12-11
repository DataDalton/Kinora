import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import RenamePreviewModal, {
	type RenamePreviewEntry,
} from "@/components/RenamePreviewModal";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => {
	const client = { get: vi.fn(), post: vi.fn() };
	return { default: client, api: client };
});
vi.mock("@/components/toast/ToastProvider", () => ({
	useToast: () => ({ success: vi.fn(), error: vi.fn(), warning: vi.fn() }),
}));

const post = vi.mocked(api.post);

function entry(
	itemId: number,
	status: RenamePreviewEntry["status"],
): RenamePreviewEntry {
	return {
		mediaType: "movie",
		itemId,
		itemTitle: `Movie ${itemId}`,
		oldPath: `/media/old/Movie ${itemId}.mkv`,
		newPath: `/media/new/Movie ${itemId}.mkv`,
		status,
		message: null,
	};
}

// jsdom has no layout, so every element reports zero size and the list would show no rows.
// Each element reports a viewport tall enough for the whole preview.
const clientHeight = Object.getOwnPropertyDescriptor(
	HTMLElement.prototype,
	"clientHeight",
);

// jsdom leaves out element scrolling, which the filter buttons call to return to the top.
const scrollTo = vi.fn();

beforeEach(() => {
	Element.prototype.scrollTo = scrollTo as typeof Element.prototype.scrollTo;
	Object.defineProperty(HTMLElement.prototype, "clientHeight", {
		configurable: true,
		get: () => 600,
	});
	post.mockReset();
	post.mockResolvedValue({
		data: {
			entries: [
				entry(1, "change"),
				entry(2, "conflict"),
				entry(3, "change"),
			],
			counts: { change: 2, unchanged: 0, conflict: 1, error: 0 },
			total: 3,
		},
	});
});

afterEach(() => {
	if (clientHeight)
		Object.defineProperty(
			HTMLElement.prototype,
			"clientHeight",
			clientHeight,
		);
});

function shownTitles() {
	return screen
		.queryAllByText(/^Movie \d$/)
		.map((element) => element.textContent);
}

describe("rename preview rows", () => {
	test("lists the previewed files and follows the filter", async () => {
		renderWithClient(
			<RenamePreviewModal
				isOpen
				scope={{
					previewEndpoint: "/movies/rename/preview",
					applyEndpoint: "/movies/rename/apply",
				}}
				onClose={() => {}}
			/>,
		);
		await waitFor(() =>
			expect(shownTitles()).toEqual(["Movie 1", "Movie 2", "Movie 3"]),
		);

		fireEvent.click(screen.getByRole("button", { name: /^Conflicts/ }));
		await waitFor(() => expect(shownTitles()).toEqual(["Movie 2"]));
		expect(scrollTo).toHaveBeenCalledWith({ top: 0 });

		fireEvent.click(screen.getByRole("button", { name: /^All/ }));
		await waitFor(() =>
			expect(shownTitles()).toEqual(["Movie 1", "Movie 2", "Movie 3"]),
		);
	});
});
