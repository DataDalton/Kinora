import { screen } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import AlbumDetailPage from "@/app/music/album/[id]/page";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => {
	const client = { get: vi.fn(), post: vi.fn(), put: vi.fn() };
	return { default: client, api: client };
});
vi.mock("next/navigation", () => ({
	useParams: () => ({ id: "7" }),
	useRouter: () => ({ push: vi.fn() }),
}));
vi.mock("next/image", () => ({
	default: ({ alt }: { alt: string }) => <span>{alt}</span>,
}));
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({
		canManage: () => true,
		hasPermission: () => true,
	}),
}));
vi.mock("@/components/InteractiveSearchModal", () => ({ default: () => null }));
vi.mock("@/components/ManualImportModal", () => ({ default: () => null }));
vi.mock("@/components/MonitoringOptionsDropdown", () => ({
	default: () => null,
}));
vi.mock("@/components/DownloadHistoryPanel", () => ({ default: () => null }));
vi.mock("@/components/FileQualityInfo", () => ({ default: () => null }));
vi.mock("@/components/TagsEditor", () => ({ default: () => null }));

const get = vi.mocked(api.get);

// More tracks than one page of the paged track list holds.
const TRACK_COUNT = 250;

function track(position: number) {
	return {
		id: position,
		title: `Track ${position}`,
		duration: 60,
		track_position: position,
		disk_number: 1,
		preview: null,
		has_file: false,
		explicit_lyrics: false,
		artist_name: "Artist",
	};
}

beforeEach(() => {
	get.mockReset();
	get.mockImplementation(async (url: string) => {
		if (url === "/music/albums/7/tracks") {
			return {
				data: Array.from({ length: TRACK_COUNT }, (_, index) =>
					track(index + 1),
				),
			};
		}
		if (url === "/music/albums/7") {
			return {
				data: {
					id: 7,
					title: "Long Album",
					artist_id: 3,
					artist_name: "Artist",
					nb_tracks: TRACK_COUNT,
					status: "wanted",
					monitored: true,
					has_file: false,
				},
			};
		}
		return { data: [] };
	});
});

describe("album page tracks", () => {
	test("loads every track of the album from the album tracks route", async () => {
		renderWithClient(<AlbumDetailPage />);
		expect(await screen.findByText(`Track ${TRACK_COUNT}`)).toBeTruthy();
		expect(get).toHaveBeenCalledWith("/music/albums/7/tracks");
		expect(get.mock.calls.some(([url]) => url === "/music/tracks")).toBe(
			false,
		);
	});
});
