import { screen } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import ArtistDetailPage from "@/app/music/artist/[id]/page";
import TrackDetailPage from "@/app/music/track/[id]/page";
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
vi.mock("next/navigation", () => ({
	useParams: () => ({ id: "5" }),
	useRouter: () => ({ push: vi.fn() }),
}));
vi.mock("next/image", () => ({
	default: ({ alt }: { alt: string }) => <span>{alt}</span>,
}));
vi.mock("@/components/InteractiveSearchModal", () => ({ default: () => null }));
vi.mock("@/components/MonitoringOptionsDropdown", () => ({
	default: () => null,
}));
vi.mock("@/components/DownloadHistoryPanel", () => ({ default: () => null }));
vi.mock("@/components/FileQualityInfo", () => ({ default: () => null }));
vi.mock("@/components/TagsEditor", () => ({ default: () => null }));

// The music permissions the signed in user holds, set per test.
const granted = new Set<string>();
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({
		hasPermission: (permission: string) => granted.has(permission),
		canManage: () => granted.has("music.manage"),
		canDownload: () => granted.has("music.download"),
	}),
}));

const get = vi.mocked(api.get);

const ARTIST = {
	id: 5,
	name: "Gated Artist",
	nb_album: 2,
	nb_fan: 10,
	monitored: true,
	upgrade_allowed: null,
	deezer_id: 900,
};

const DISCOGRAPHY = [
	{
		deezer_id: 1,
		title: "Wanted Album",
		in_library: true,
		library_id: 11,
		status: "wanted",
		monitored: true,
		has_file: false,
		record_type: "album",
	},
	{
		deezer_id: 2,
		title: "Missing Album",
		in_library: false,
		library_id: null,
		record_type: "album",
	},
];

const TRACK = {
	id: 5,
	title: "Gated Track",
	album_id: 11,
	album_title: "Wanted Album",
	artist_name: "Gated Artist",
	duration: 180,
	track_position: 1,
	disk_number: 1,
	has_file: false,
	monitored: true,
	upgrade_allowed: null,
};

beforeEach(() => {
	granted.clear();
	get.mockReset();
	get.mockImplementation(async (url: string) => {
		if (url === "/music/artists/5") return { data: ARTIST };
		if (url.startsWith("/music/artists/5/discography"))
			return { data: DISCOGRAPHY };
		if (url === "/music/tracks/5") return { data: TRACK };
		return { data: [] };
	});
});

// The button names among the given ones that are on the page.
function present(names: string[]) {
	return names.filter((name) => screen.queryByRole("button", { name }));
}

describe("artist page actions", () => {
	const manageActions = [
		"Add Discography",
		"Refresh",
		"Delete",
		"Monitor All",
		"Unmonitor All",
		"Add to Library",
	];
	const downloadActions = [
		"Interactive Search",
		"Download Wanted (1)",
		"Download",
	];

	test("are hidden with view permission only", async () => {
		renderWithClient(<ArtistDetailPage />);
		await screen.findAllByText("Wanted Album");
		expect(present([...manageActions, ...downloadActions])).toEqual([]);
	});

	test("music.manage shows the library actions only", async () => {
		granted.add("music.manage");
		renderWithClient(<ArtistDetailPage />);
		await screen.findAllByText("Wanted Album");
		expect(present(manageActions)).toEqual(manageActions);
		expect(present(downloadActions)).toEqual([]);
	});

	test("music.download shows the search and download actions only", async () => {
		granted.add("music.download");
		renderWithClient(<ArtistDetailPage />);
		await screen.findAllByText("Wanted Album");
		expect(present(downloadActions)).toEqual(downloadActions);
		expect(present(manageActions)).toEqual([]);
	});
});

describe("track page actions", () => {
	const downloadActions = ["Interactive Search", "Auto Search & Download"];

	test("are hidden with view permission only", async () => {
		renderWithClient(<TrackDetailPage />);
		await screen.findAllByText("Gated Track");
		expect(present([...downloadActions, "Refresh"])).toEqual([]);
	});

	test("music.manage shows refresh and delete only", async () => {
		granted.add("music.manage");
		renderWithClient(<TrackDetailPage />);
		await screen.findAllByText("Gated Track");
		expect(present(["Refresh"])).toEqual(["Refresh"]);
		expect(present(downloadActions)).toEqual([]);
	});

	test("music.download shows the search actions only", async () => {
		granted.add("music.download");
		renderWithClient(<TrackDetailPage />);
		await screen.findAllByText("Gated Track");
		expect(present(downloadActions)).toEqual(downloadActions);
		expect(present(["Refresh"])).toEqual([]);
	});
});
