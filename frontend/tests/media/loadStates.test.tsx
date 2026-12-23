import { fireEvent, screen } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import MovieDetailPage from "@/app/movies/[id]/page";
import MoviesPage from "@/app/movies/page";
import ShowsPage from "@/app/shows/page";
import AnimePage from "@/app/anime/page";
import MusicPage from "@/app/music/page";
import NotFound from "@/app/not-found";
import ErrorPage from "@/app/error";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => {
	const client = { get: vi.fn(), post: vi.fn() };
	return { default: client, api: client };
});
vi.mock("next/navigation", () => ({
	useParams: () => ({ id: "12" }),
	useRouter: () => ({ push: vi.fn(), back: vi.fn(), replace: vi.fn() }),
	usePathname: () => "/movies",
	useSearchParams: () => new URLSearchParams(),
}));
vi.mock("next/image", () => ({
	default: ({ alt }: { alt: string }) => <span>{alt}</span>,
}));
vi.mock("@/components/LibraryImportModal", () => ({ default: () => null }));
vi.mock("@/components/toast/ToastProvider", () => ({
	useToast: () => ({ success: vi.fn(), error: vi.fn(), info: vi.fn() }),
}));
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({
		isAdmin: true,
		hasPermission: () => true,
		canManage: () => true,
		canView: () => true,
	}),
}));

const get = vi.mocked(api.get);
const fail = (status: number) => async () => {
	throw Object.assign(new Error("request failed"), {
		response: { status, data: { detail: "The server said no" } },
	});
};
const EMPTY = {
	movies: [],
	shows: [],
	anime: [],
	artists: [],
	albums: [],
	tracks: [],
	total: 0,
};

beforeEach(() => {
	get.mockReset();
});

describe("detail pages", () => {
	test("a failed load offers a retry", async () => {
		get.mockImplementation(fail(503));
		renderWithClient(<MovieDetailPage />);
		expect(await screen.findByText(/^Couldn't load/)).toBeTruthy();
		expect(screen.getByText("The server said no")).toBeTruthy();
		expect(screen.getByText("Retry")).toBeTruthy();
		expect(screen.queryByText(/not found/i)).toBeNull();
	});

	test("a missing item is called missing", async () => {
		get.mockImplementation(fail(404));
		renderWithClient(<MovieDetailPage />);
		expect(await screen.findAllByText("Movie not found")).toBeTruthy();
		expect(screen.queryByText("Retry")).toBeNull();
	});
});

describe("library lists", () => {
	test.each([
		["movies", MoviesPage],
		["shows", ShowsPage],
		["anime", AnimePage],
		["music", MusicPage],
	])("%s that fail to load can be retried", async (_name, Page) => {
		get.mockImplementation(fail(503));
		renderWithClient(<Page />);
		fireEvent.click(await screen.findByText("Retry"));
		expect(screen.getByText(/^Couldn't load/)).toBeTruthy();
	});

	test.each([
		["movies", MoviesPage],
		["shows", ShowsPage],
		["anime", AnimePage],
	])("empty %s offer a way to add something", async (_name, Page) => {
		get.mockResolvedValue({ data: EMPTY });
		renderWithClient(<Page />);
		expect(await screen.findByText(/empty|No .* yet/i)).toBeTruthy();
		expect(screen.queryByText("Retry")).toBeNull();
		const links = screen
			.getAllByRole("link")
			.map((link) => link.getAttribute("href"));
		expect(links.some((href) => href?.startsWith("/search"))).toBe(true);
	});
});

describe("pages outside the library", () => {
	test("an unknown address leads back to the dashboard", () => {
		renderWithClient(<NotFound />);
		expect(
			screen
				.getAllByRole("link")
				.some((link) => link.getAttribute("href") === "/"),
		).toBe(true);
	});

	test("a page that broke can be tried again", () => {
		const reset = vi.fn();
		vi.spyOn(console, "error").mockImplementation(() => {});
		renderWithClient(
			<ErrorPage error={new Error("broken")} reset={reset} />,
		);
		fireEvent.click(screen.getByRole("button", { name: /try again/i }));
		expect(reset).toHaveBeenCalled();
	});
});
