import { screen, waitFor } from "@testing-library/react";
import { QueryClient } from "@tanstack/react-query";
import { expect, test, vi } from "vitest";
import {
	CHECK_AFTER_MS,
	refreshCardPages,
	RELOAD_AFTER_MS,
	useCardPages,
} from "@/hooks/useCardPages";
import { refreshWatchState } from "@/lib/api/watchState";
import { renderWithClient } from "../renderWithClient";

interface Page {
	items: string[];
	more: boolean;
}

const KEY = ["watch-browse", "movies"];
const PAGES: Page[] = [
	{ items: ["a", "b"], more: true },
	{ items: ["c", "d"], more: true },
	{ items: ["e"], more: false },
];

function loadedClient(ageMs: number) {
	const client = new QueryClient();
	client.setQueryData(
		KEY,
		{ pages: PAGES, pageParams: [0, 2, 4] },
		{ updatedAt: Date.now() - ageMs },
	);
	return client;
}

const loader = (pages: Page[]) =>
	vi.fn(async (offset: number) => pages[offset / 2]);
const shown = (client: QueryClient) =>
	client.getQueryData<{ pages: Page[] }>(KEY)?.pages;

test("a list just loaded is not read again", async () => {
	const load = loader(PAGES);
	await refreshCardPages(loadedClient(1_000), KEY, load);
	expect(load).not.toHaveBeenCalled();
});

test("an unchanged list costs one request, whatever was loaded", async () => {
	const client = loadedClient(CHECK_AFTER_MS + 1);
	const load = loader(PAGES.map((page) => ({ ...page })));
	await refreshCardPages(client, KEY, load);
	expect(load.mock.calls).toEqual([[0]]);
	expect(shown(client)).toEqual(PAGES);
});

test("a changed first page reads the others too and replaces the list once", async () => {
	const client = loadedClient(CHECK_AFTER_MS + 1);
	const fresh: Page[] = [
		{ items: ["new", "a"], more: true },
		{ items: ["b", "c"], more: false },
		{ items: [], more: false },
	];
	await refreshCardPages(client, KEY, loader(fresh));
	expect(shown(client)).toEqual(fresh.slice(0, 2));
});

test("an old list is read in full, so later pages do not stay behind", async () => {
	const load = loader(PAGES);
	await refreshCardPages(loadedClient(RELOAD_AFTER_MS + 1), KEY, load);
	expect(load.mock.calls.map(([offset]) => offset)).toEqual([0, 2, 4]);
});

test("a watch state change refreshes the list on screen", async () => {
	let title = "Unwatched";
	const load = vi.fn(async () => ({ items: [title], more: false }));
	function List() {
		const query = useCardPages<Page>(KEY, load);
		return <p>{query.data?.pages.flatMap((page) => page.items)}</p>;
	}
	const { queryClient } = renderWithClient(<List />);
	await screen.findByText("Unwatched");
	title = "Watched";
	refreshWatchState(queryClient);
	await screen.findByText("Watched");
	await waitFor(() => expect(load).toHaveBeenCalledTimes(2));
});
