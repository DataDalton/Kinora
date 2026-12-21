import type { ComponentType } from "react";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import MoviesPage from "@/app/movies/page";
import ShowsPage from "@/app/shows/page";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => {
	const client = { get: vi.fn(), post: vi.fn() };
	return { default: client, api: client };
});
vi.mock("next/image", () => ({
	default: ({ alt }: { alt: string }) => <span>{alt}</span>,
}));
vi.mock("@/components/LibraryImportModal", () => ({ default: () => null }));
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({
		isAdmin: true,
		hasPermission: () => true,
		canManage: () => true,
	}),
}));
vi.mock("@/components/BulkSelectionToolbar", () => ({ default: () => null }));

const get = vi.mocked(api.get);

// One page of rows from a library holding three pages in total.
function row(id: number, title: string) {
	return {
		id,
		title,
		original_title: title,
		overview: "",
		poster_path: null,
		release_date: "2020-01-01",
		first_air_date: "2020-01-01",
		rating: 7,
		status: "wanted",
		monitored: true,
		has_file: false,
		tags: [],
	};
}

const CASES: [string, ComponentType, string, string][] = [
	["movies", MoviesPage, "/movies", "Search your movie library..."],
	["shows", ShowsPage, "/shows", "Search your TV show library..."],
];

beforeEach(() => {
	get.mockReset();
	get.mockImplementation(async (url: string, config?: any) => {
		const page = config?.params?.page ?? 1;
		const rows = [row(page * 10 + 1, `Title page ${page}`)];
		return {
			data: { movies: rows, shows: rows, total: 60 },
		};
	});
});

// The query parameters of the most recent list request.
function lastParams(): { page?: number; status?: string; search?: string } {
	return (get.mock.calls.at(-1)?.[1] as any)?.params ?? {};
}

describe.each(CASES)("%s list paging", (_, Page, url, placeholder) => {
	test("changing the status filter returns to the first page", async () => {
		renderWithClient(<Page />);
		await screen.findByText("Page 1 of 3");
		fireEvent.click(screen.getByText("Next"));
		await screen.findByText("Page 2 of 3");
		fireEvent.click(screen.getByRole("button", { name: "Wanted" }));
		await screen.findByText("Page 1 of 3");
		await waitFor(() => expect(lastParams().page).toBe(1));
		expect(get.mock.calls.at(-1)?.[0]).toBe(url);
		expect(lastParams().status).toBe("wanted");
	});

	test("a typed word is searched once, and the rows stay until the answer", async () => {
		renderWithClient(<Page />);
		await screen.findByRole("heading", { name: "Title page 1" });
		const before = get.mock.calls.length;
		let answer: (value: unknown) => void = () => {};
		const box = screen.getByPlaceholderText<HTMLInputElement>(placeholder);
		get.mockImplementation(
			() => new Promise((resolve) => (answer = resolve)) as never,
		);
		for (const value of ["Ni", "Nig", "Night "])
			fireEvent.change(box, { target: { value } });
		expect(box.value).toBe("Night ");
		expect(get.mock.calls.length).toBe(before);
		await waitFor(() => expect(lastParams().search).toBe("Night"));
		expect(get.mock.calls.length).toBe(before + 1);
		expect(
			(get.mock.calls.at(-1)?.[1] as { signal?: unknown }).signal,
		).toBeInstanceOf(AbortSignal);
		expect(
			screen.getByRole("heading", { name: "Title page 1" }),
		).toBeTruthy();

		const rows = [row(90, "Night Train")];
		answer({ data: { movies: rows, shows: rows, total: 1 } });
		await screen.findByRole("heading", { name: "Night Train" });
		expect(
			screen.queryByRole("heading", { name: "Title page 1" }),
		).toBeNull();
	});

	test("typing a search returns to the first page", async () => {
		renderWithClient(<Page />);
		await screen.findByText("Page 1 of 3");
		fireEvent.click(screen.getByText("Next"));
		await screen.findByText("Page 2 of 3");
		fireEvent.change(screen.getByPlaceholderText(placeholder), {
			target: { value: "Title" },
		});
		await screen.findByText("Page 1 of 3");
	});

	test("the search text goes to the server and its rows show as returned", async () => {
		renderWithClient(<Page />);
		await screen.findByText("Page 1 of 3");
		fireEvent.change(screen.getByPlaceholderText(placeholder), {
			target: { value: "  Matching  " },
		});
		await waitFor(() => expect(lastParams().search).toBe("Matching"));
		expect(get.mock.calls.at(-1)?.[0]).toBe(url);
		// The rows the server returns are shown even when their titles do not contain the text.
		expect(
			(await screen.findAllByText("Title page 1")).length,
		).toBeGreaterThan(0);
	});

	test("the pager stays when the search matches nothing on this page", async () => {
		renderWithClient(<Page />);
		await screen.findByText("Page 1 of 3");
		fireEvent.change(screen.getByPlaceholderText(placeholder), {
			target: { value: "no such title" },
		});
		// The search refetches from the server, and the pager returns with the new page.
		expect(await screen.findByText("Page 1 of 3")).toBeTruthy();
		expect(screen.getByText("Next")).toBeTruthy();
	});
});
