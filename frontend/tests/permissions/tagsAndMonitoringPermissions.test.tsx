import { fireEvent, screen } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import TagsEditor from "@/components/TagsEditor";
import MonitoringOptionsDropdown from "@/components/MonitoringOptionsDropdown";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => {
	const client = {
		get: vi.fn(),
		post: vi.fn(),
		put: vi.fn(),
		delete: vi.fn(),
	};
	return { default: client, api: client };
});

// The permissions the signed in user holds, set per test.
const granted = new Set<string>();
const LIBRARY_BY_TYPE: Record<string, string> = {
	movie: "movies",
	show: "shows",
	anime: "anime",
	album: "music",
	artist: "music",
	track: "music",
};
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({
		canManage: (mediaType: string) =>
			granted.has(`${LIBRARY_BY_TYPE[mediaType]}.manage`),
	}),
}));

const get = vi.mocked(api.get);
const ACTION = { id: 3, name: "Action", color: "#ef4444" };
const DRAMA = { id: 4, name: "Drama", color: null };

beforeEach(() => {
	granted.clear();
	get.mockReset();
	get.mockImplementation(async (url: string) => ({
		data: url === "/tags/" ? [ACTION, DRAMA] : [ACTION],
	}));
});

describe.each([
	["movie", "movies.manage"],
	["show", "shows.manage"],
	["anime", "anime.manage"],
	["album", "music.manage"],
	["artist", "music.manage"],
] as const)("%s tags", (mediaType, permission) => {
	test("are read-only without manage permission", async () => {
		renderWithClient(<TagsEditor mediaType={mediaType} mediaId={1} />);
		expect(await screen.findByText("Action")).toBeTruthy();
		expect(screen.queryByTitle("Remove tag")).toBeNull();
		expect(screen.queryByText("Add Tag")).toBeNull();
	});

	test("can be added, removed and created with manage permission", async () => {
		granted.add(permission);
		renderWithClient(<TagsEditor mediaType={mediaType} mediaId={1} />);
		expect(await screen.findByText("Action")).toBeTruthy();
		expect(screen.getByTitle("Remove tag")).toBeTruthy();
		fireEvent.click(screen.getByText("Add Tag"));
		expect(await screen.findByText("Drama")).toBeTruthy();
		expect(screen.getByText("Create new tag")).toBeTruthy();
	});
});

describe("monitoring control", () => {
	const state = { monitored: true, upgradeAllowed: null };

	test("is disabled without manage permission", () => {
		renderWithClient(
			<MonitoringOptionsDropdown
				mediaType="track"
				mediaId={1}
				section="monitoring"
				currentState={state}
			/>,
		);
		const button = screen.getByRole("button", { name: /Monitored/ });
		expect((button as HTMLButtonElement).disabled).toBe(true);
	});

	test("is enabled with manage permission", () => {
		granted.add("music.manage");
		renderWithClient(
			<MonitoringOptionsDropdown
				mediaType="track"
				mediaId={1}
				section="monitoring"
				currentState={state}
			/>,
		);
		const button = screen.getByRole("button", { name: /Monitored/ });
		expect((button as HTMLButtonElement).disabled).toBe(false);
	});
});
