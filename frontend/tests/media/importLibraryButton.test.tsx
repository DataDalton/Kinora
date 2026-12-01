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
vi.mock("@/components/BulkSelectionToolbar", () => ({ default: () => null }));

// The signed in user's admin flag, set per test.
const permissionState = { isAdmin: false };
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({
		isAdmin: permissionState.isAdmin,
		hasPermission: (permission: string) =>
			permission === "system.admin" ? permissionState.isAdmin : true,
		canManage: () => true,
	}),
}));

const get = vi.mocked(api.get);

const CASES: [string, ComponentType, string][] = [
	["movies", MoviesPage, "Add New Movie"],
	["shows", ShowsPage, "Add New Show"],
	["anime", AnimePage, "Add New Anime"],
	["music", MusicPage, "Add Music"],
];

beforeEach(() => {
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

describe.each(CASES)("%s Import Library button", (_, Page, addLabel) => {
	test("shows for a system admin", async () => {
		permissionState.isAdmin = true;
		renderWithClient(<Page />);
		await screen.findByText(addLabel);
		expect(screen.getByText("Import Library")).toBeTruthy();
	});

	test("stays hidden for a user without system admin", async () => {
		permissionState.isAdmin = false;
		renderWithClient(<Page />);
		await screen.findByText(addLabel);
		expect(screen.queryByText("Import Library")).toBeNull();
	});
});
