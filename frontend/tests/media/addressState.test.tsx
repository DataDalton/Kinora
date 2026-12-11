import {
	act,
	fireEvent,
	render,
	screen,
	waitFor,
} from "@testing-library/react";
import { renderToString } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import MusicPage from "@/app/music/page";
import LibraryImportModal from "@/components/LibraryImportModal";
import { useGenreFilter } from "@/components/GenreFilter";
import { replaceAddressSearch, useAddressSearch } from "@/lib/useAddressSearch";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => {
	const client = { get: vi.fn(), post: vi.fn() };
	return { default: client, api: client };
});
vi.mock("next/image", () => ({
	default: ({ alt }: { alt: string }) => <span>{alt}</span>,
}));
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({
		isAdmin: true,
		hasPermission: () => true,
		canManage: () => true,
	}),
}));
vi.mock("@/components/BulkSelectionToolbar", () => ({ default: () => null }));

const get = vi.mocked(api.get);

// Root folders the import modal reads, set per test.
let rootFolders: unknown[] = [];

beforeEach(() => {
	get.mockReset();
	rootFolders = [];
	window.history.replaceState(null, "", "/");
	get.mockImplementation(async (url: string) => {
		if (url === "/root-folders") return { data: rootFolders };
		if (url === "/media-profiles/") return { data: [] };
		if (url.endsWith("/genres")) return { data: { genres: [] } };
		if (url.startsWith("/media-types"))
			return { data: { media_types: [], scopes: [] } };
		return {
			data: { artists: [], albums: [], tracks: [], total: 0 },
		};
	});
});

afterEach(() => {
	window.history.replaceState(null, "", "/");
});

function isActiveTab(name: RegExp) {
	return screen
		.getByRole("button", { name })
		.className.includes("bg-primary");
}

describe("music view from the address", () => {
	test("opens the artists view without a view in the address", async () => {
		renderWithClient(<MusicPage />);
		expect(
			await screen.findByText("No artists found in your library."),
		).toBeTruthy();
		expect(isActiveTab(/^Artists/)).toBe(true);
	});

	test("?view=albums opens the albums view", async () => {
		window.history.replaceState(null, "", "/music?view=albums");
		renderWithClient(<MusicPage />);
		expect(
			await screen.findByText("No albums found in your library."),
		).toBeTruthy();
		expect(isActiveTab(/^Albums/)).toBe(true);
		expect(isActiveTab(/^Artists/)).toBe(false);
	});

	test("a picked view replaces the one from the address", async () => {
		window.history.replaceState(null, "", "/music?view=albums");
		renderWithClient(<MusicPage />);
		await screen.findByText("No albums found in your library.");
		fireEvent.click(screen.getByRole("button", { name: /^Tracks/ }));
		expect(
			await screen.findByText("No tracks found in your library."),
		).toBeTruthy();
		fireEvent.click(screen.getByRole("button", { name: /^Artists/ }));
		expect(
			await screen.findByText("No artists found in your library."),
		).toBeTruthy();
	});

	test("other view values open the artists view", async () => {
		window.history.replaceState(null, "", "/music?view=tracks");
		renderWithClient(<MusicPage />);
		expect(
			await screen.findByText("No artists found in your library."),
		).toBeTruthy();
	});
});

function GenreProbe({ onChange }: { onChange?: () => void }) {
	const [genres, changeGenres] = useGenreFilter(onChange);
	return (
		<div>
			<p data-testid="genres">{genres.join("|")}</p>
			<button type="button" onClick={() => changeGenres(["Jazz"])}>
				Pick jazz
			</button>
			<button type="button" onClick={() => changeGenres([])}>
				Clear
			</button>
		</div>
	);
}

describe("genre filter from the address", () => {
	test("reads ?genre= on the first client render", () => {
		window.history.replaceState(
			null,
			"",
			"/movies?genre=Drama&genre=Action",
		);
		render(<GenreProbe />);
		expect(screen.getByTestId("genres").textContent).toBe("Drama|Action");
	});

	test("the server render shows no genres, so hydration matches", () => {
		window.history.replaceState(null, "", "/movies?genre=Drama");
		const html = renderToString(<GenreProbe />);
		expect(html).toContain('data-testid="genres"></p>');
	});

	test("a change writes the address, keeps other parameters and runs onChange", () => {
		window.history.replaceState(
			null,
			"",
			"/music?view=albums&genre=Pop#top",
		);
		const onChange = vi.fn();
		render(<GenreProbe onChange={onChange} />);
		expect(screen.getByTestId("genres").textContent).toBe("Pop");

		fireEvent.click(screen.getByText("Pick jazz"));
		expect(screen.getByTestId("genres").textContent).toBe("Jazz");
		expect(window.location.pathname).toBe("/music");
		expect(window.location.search).toBe("?view=albums&genre=Jazz");
		expect(window.location.hash).toBe("#top");
		expect(onChange).toHaveBeenCalledTimes(1);

		fireEvent.click(screen.getByText("Clear"));
		expect(screen.getByTestId("genres").textContent).toBe("");
		expect(window.location.search).toBe("?view=albums");
		expect(onChange).toHaveBeenCalledTimes(2);
	});
});

function SearchProbe() {
	return <p data-testid="search">{useAddressSearch()}</p>;
}

describe("address search", () => {
	test("replaceAddressSearch re-renders every reader", () => {
		window.history.replaceState(null, "", "/shows?genre=Drama");
		render(
			<>
				<SearchProbe />
				<SearchProbe />
			</>,
		);
		act(() => replaceAddressSearch("?genre=Crime"));
		for (const probe of screen.getAllByTestId("search")) {
			expect(probe.textContent).toBe("?genre=Crime");
		}
		expect(window.location.pathname).toBe("/shows");
	});
});

const folder = (
	id: number,
	rootPath: string,
	priority: number,
	isActive: boolean,
	isDefault: boolean,
) => ({
	id,
	media_type: "movies",
	name: `Folder ${id}`,
	root_path: rootPath,
	priority,
	is_active: isActive,
	is_default: isDefault,
});

function destinationInput() {
	return screen.getByPlaceholderText("/media/movies") as HTMLInputElement;
}

describe("import modal destination", () => {
	test("prefers the active default root folder", async () => {
		rootFolders = [
			folder(1, "/first", 1, true, false),
			folder(2, "/inactive-default", 0, false, true),
			folder(3, "/default", 3, true, true),
		];
		renderWithClient(
			<LibraryImportModal isOpen onClose={() => {}} mediaType="movie" />,
		);
		expect(await screen.findByDisplayValue("/default")).toBeTruthy();
	});

	test("without a default, takes the active folder with the lowest priority", async () => {
		rootFolders = [
			folder(1, "/later", 5, true, false),
			folder(2, "/inactive", 0, false, false),
			folder(3, "/sooner", 2, true, false),
		];
		renderWithClient(
			<LibraryImportModal isOpen onClose={() => {}} mediaType="movie" />,
		);
		expect(await screen.findByDisplayValue("/sooner")).toBeTruthy();
	});

	test("leaves the field empty when no folder is active", async () => {
		rootFolders = [folder(1, "/inactive", 1, false, true)];
		renderWithClient(
			<LibraryImportModal isOpen onClose={() => {}} mediaType="movie" />,
		);
		await waitFor(() =>
			expect(get).toHaveBeenCalledWith("/root-folders", {
				params: { media_type: "movies" },
			}),
		);
		expect(screen.queryByDisplayValue("/inactive")).toBeNull();
	});

	test("a path typed before the folders load is kept", async () => {
		let releaseFolders: () => void = () => {};
		const folderGate = new Promise<void>((resolve) => {
			releaseFolders = resolve;
		});
		const fallback = get.getMockImplementation()!;
		get.mockImplementation(async (url: string, config?: unknown) => {
			if (url === "/root-folders") await folderGate;
			return fallback(url, config as never);
		});
		rootFolders = [folder(1, "/default", 1, true, true)];
		renderWithClient(
			<LibraryImportModal isOpen onClose={() => {}} mediaType="movie" />,
		);
		await screen.findByPlaceholderText("/media/movies");
		fireEvent.change(destinationInput(), {
			target: { value: "/typed" },
		});
		releaseFolders();
		await waitFor(() =>
			expect(get).toHaveBeenCalledWith("/root-folders", {
				params: { media_type: "movies" },
			}),
		);
		await new Promise((resolve) => setTimeout(resolve, 20));
		expect(destinationInput().value).toBe("/typed");
	});
});
