import { useState } from "react";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import BulkSelectionToolbar from "@/components/BulkSelectionToolbar";
import { loadMatchingItems, loadMatchingMusic } from "@/lib/librarySelection";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => {
	const client = { get: vi.fn(), post: vi.fn() };
	return { default: client, api: client };
});

const toast = vi.hoisted(() => ({
	success: vi.fn(),
	error: vi.fn(),
	warning: vi.fn(),
	info: vi.fn(),
}));
vi.mock("@/components/toast/ToastProvider", () => ({
	useToast: () => toast,
}));

const get = vi.mocked(api.get);
const post = vi.mocked(api.post);

const TAGS = [
	{ id: 4, name: "Classic", color: null },
	{ id: 9, name: "Kids", color: null },
];
const completed = vi.fn();

beforeEach(() => {
	vi.clearAllMocks();
	get.mockImplementation(async (url: string) => ({
		data:
			url === "/tags/"
				? TAGS
				: url === "/media-profiles/"
					? [{ id: 7, name: "High Quality" }]
					: [],
	}));
	post.mockImplementation(async (_url: string, body: any) => ({
		data: { processed: body.ids.length, failed: 0, errors: [] },
	}));
});

// A list of totalCount movies showing the first two, with the selection kept as a page does.
function Harness({
	mediaType = "movie",
	initial = [1, 2],
	totalCount = 60,
	hiddenActions,
}: any) {
	const [selectedIds, setSelectedIds] = useState<number[]>(initial);
	return (
		<BulkSelectionToolbar
			mediaType={mediaType}
			selectedIds={selectedIds}
			onSelectionChange={setSelectedIds}
			pageIds={[1, 2]}
			totalCount={totalCount}
			loadMatching={async () => ({
				ids: Array.from({ length: totalCount }, (_, i) => i + 1),
				tags: [{ ...TAGS[0], ids: [2, 40, 50] }],
			})}
			onSelectionModeToggle={() => {}}
			isSelectionMode
			onOperationComplete={completed}
			hiddenActions={hiddenActions}
		/>
	);
}

function openActions(props: any = {}) {
	renderWithClient(<Harness {...props} />);
	fireEvent.click(screen.getByRole("button", { name: /Actions/ }));
}

const button = (name: string | RegExp) => screen.getByRole("button", { name });
const lastButton = (name: string) =>
	screen.getAllByRole("button", { name }).at(-1)!;

describe("actions menu", () => {
	test("every action shows when none are hidden", () => {
		openActions();
		for (const label of [
			"Rename Files",
			"Add Tags",
			"Remove Tags",
			"Change Media Profile",
			"Monitor Selected",
		]) {
			expect(screen.getByText(label)).toBeTruthy();
		}
	});

	test("hidden actions are left out of the menu", () => {
		openActions({
			mediaType: "track",
			hiddenActions: [
				"rename",
				"add-tags",
				"remove-tags",
				"change-profile",
			],
		});
		for (const label of [
			"Rename Files",
			"Add Tags",
			"Remove Tags",
			"Change Media Profile",
			"Select by Tag",
		]) {
			expect(screen.queryByText(label)).toBeNull();
		}
		for (const label of [
			"Monitor Selected",
			"Rescan Files",
			"Refresh Metadata",
			"Remove from Library",
			"Delete from Disk",
		]) {
			expect(screen.getByText(label)).toBeTruthy();
		}
	});
});

describe("applying an action", () => {
	test.each([
		["Add Tags", { add_tags: [4, 9], remove_tags: [] }, /Added 2 tags/],
		[
			"Remove Tags",
			{ add_tags: [], remove_tags: [4, 9] },
			/Removed 2 tags/,
		],
	])("%s sends the ticked tags", async (label, body, message) => {
		openActions();
		fireEvent.click(button(label));
		fireEvent.click(await screen.findByText("Classic"));
		fireEvent.click(screen.getByText("Kids"));
		fireEvent.click(lastButton(label));
		await waitFor(() =>
			expect(post).toHaveBeenCalledWith("/bulk/movie/tags", {
				ids: [1, 2],
				...body,
			}),
		);
		await waitFor(() =>
			expect(toast.success).toHaveBeenCalledWith(
				expect.stringMatching(message),
			),
		);
		expect(completed).toHaveBeenCalled();
	});

	test("changing the profile sends the chosen one", async () => {
		openActions();
		fireEvent.click(button("Change Media Profile"));
		fireEvent.click(await screen.findByText("High Quality"));
		fireEvent.click(screen.getAllByRole("button").at(-1)!);
		await waitFor(() =>
			expect(post).toHaveBeenCalledWith("/bulk/movie/media-profile", {
				ids: [1, 2],
				media_profile_id: 7,
			}),
		);
		await waitFor(() =>
			expect(toast.success).toHaveBeenCalledWith(
				"Changed the media profile of 2 movies",
			),
		);
	});

	test("a failure shows the server's reason and keeps the selection", async () => {
		post.mockRejectedValue({
			response: { data: { detail: "No tags given" } },
		});
		openActions();
		fireEvent.click(button("Monitor Selected"));
		await waitFor(() =>
			expect(toast.error).toHaveBeenCalledWith(
				"Couldn't change 2 movies",
				{ description: "No tags given" },
			),
		);
		expect(screen.getByText(/2 of 60/)).toBeTruthy();
		expect(completed).not.toHaveBeenCalled();
	});

	test("items that failed are named beside the ones that worked", async () => {
		post.mockResolvedValue({
			data: { processed: 1, failed: 1, errors: ["Refresh 2: gone"] },
		});
		openActions();
		fireEvent.click(button("Refresh Metadata"));
		await waitFor(() =>
			expect(toast.warning).toHaveBeenCalledWith(
				"Refreshed the metadata of 1 movie",
				{
					description:
						"1 movie could not be changed. Refresh 2: gone",
				},
			),
		);
	});
});

describe("selecting", () => {
	test("select all covers every page, and deleting names the true number", async () => {
		renderWithClient(<Harness initial={[]} />);
		fireEvent.click(button("Select All (60)"));
		expect(await screen.findByText(/60 of 60/)).toBeTruthy();
		fireEvent.click(button(/Actions/));
		fireEvent.click(screen.getByText("Delete from Disk"));
		expect(
			screen.getByText(/permanently delete 60 movies from disk/),
		).toBeTruthy();
		expect(post).not.toHaveBeenCalled();
		fireEvent.click(button("Delete Files"));
		// Slow work goes out in small groups that add up to the whole selection.
		await waitFor(() =>
			expect(toast.success).toHaveBeenCalledWith(
				"Deleted 60 movies from disk",
			),
		);
		const sent = post.mock.calls.flatMap(([, body]: any) => body.ids);
		expect(new Set(sent).size).toBe(60);
		expect(post.mock.calls.length).toBeGreaterThan(1);
	});

	test("the open page can be selected on its own", () => {
		renderWithClient(<Harness initial={[]} />);
		fireEvent.click(button("Select Page"));
		expect(screen.getByText(/2 of 60/)).toBeTruthy();
	});

	test("a tag selects its items on every page", async () => {
		renderWithClient(<Harness initial={[]} />);
		fireEvent.click(button("Select by Tag"));
		fireEvent.click(await screen.findByText("Classic"));
		expect(screen.getByText(/3 of 60/)).toBeTruthy();
	});
});

describe("loading what a list matches", () => {
	test("movies, shows and anime ask the server with the list's filters", async () => {
		get.mockResolvedValue({ data: { ids: [3], tags: [] } });
		expect(
			await loadMatchingItems("shows", { search: "x", genre: ["Noir"] }),
		).toEqual({ ids: [3], tags: [] });
		expect(get).toHaveBeenCalledWith(
			"/shows/ids",
			expect.objectContaining({
				params: { search: "x", genre: ["Noir"] },
			}),
		);
	});

	test("music reads every page and gathers the tags", async () => {
		get.mockImplementation(async (_url: string, config: any) => {
			const { page, limit } = config.params;
			const count = page === 1 ? limit : 3;
			return {
				data: {
					albums: Array.from({ length: count }, (_, i) => ({
						id: page * 1000 + i,
						tags: i === 0 ? [TAGS[0]] : [],
					})),
				},
			};
		});
		const found = await loadMatchingMusic("albums", { status: "wanted" });
		expect(found.ids).toHaveLength(203);
		expect(found.tags).toEqual([{ ...TAGS[0], ids: [1000, 2000] }]);
	});
});
