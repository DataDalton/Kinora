import type { ComponentType } from "react";
import { screen } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import MoviesPage from "@/app/movies/page";
import ShowsPage from "@/app/shows/page";
import AnimePage from "@/app/anime/page";
import MusicPage from "@/app/music/page";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => {
	const client = { get: vi.fn(), post: vi.fn() };
	return { default: client, api: client };
});
vi.mock("next/image", () => ({
	default: ({ alt }: { alt: string }) => <span>{alt}</span>,
}));
vi.mock("@/components/LibraryImportModal", () => ({ default: () => null }));
vi.mock("@/components/BulkSelectionToolbar", () => ({
	default: () => <div>bulk toolbar</div>,
}));

// The permissions the signed in user holds, set per test.
const granted = new Set<string>();
const LIBRARIES = ["movies", "shows", "anime", "music"];
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({
		isAdmin: false,
		hasPermission: (permission: string) => granted.has(permission),
		canManage: (library: string) => granted.has(`${library}.manage`),
	}),
}));

const get = vi.mocked(api.get);

beforeEach(() => {
	granted.clear();
	get.mockReset();
	get.mockResolvedValue({
		data: {
			movies: [],
			shows: [],
			anime: [],
			artists: [],
			albums: [],
			tracks: [],
			total: 0,
		},
	});
});

const CASES: [string, ComponentType][] = [
	["movies", MoviesPage],
	["shows", ShowsPage],
	["anime", AnimePage],
	["music", MusicPage],
];

describe.each(CASES)("%s list", (library, Page) => {
	test("shows the bulk toolbar with manage permission", async () => {
		granted.add(`${library}.manage`);
		renderWithClient(<Page />);
		expect(await screen.findByText("bulk toolbar")).toBeTruthy();
	});

	test("leaves out the bulk toolbar with view permission only", () => {
		granted.add(`${library}.view`);
		renderWithClient(<Page />);
		expect(screen.queryByText("bulk toolbar")).toBeNull();
	});

	test("manage on every other library leaves the toolbar out", () => {
		for (const other of LIBRARIES) {
			if (other !== library) granted.add(`${other}.manage`);
		}
		renderWithClient(<Page />);
		expect(screen.queryByText("bulk toolbar")).toBeNull();
	});
});
