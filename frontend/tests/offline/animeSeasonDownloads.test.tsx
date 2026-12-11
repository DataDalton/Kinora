import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import AnimeSeasonDownloads, {
	animeDownloadSeasons,
} from "@/components/offline/AnimeSeasonDownloads";

const granted = new Set<string>();
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({
		hasPermission: (permission: string) => granted.has(permission),
		loading: false,
	}),
}));
vi.mock("@/components/offline/DeviceDownloadButton", () => ({
	default: ({ title }: { title: string }) => (
		<button aria-label={`Download ${title} to this device`} />
	),
}));

const EPISODES = [
	{ season_number: null, has_file: true },
	{ season_number: 1, has_file: true },
	{ season_number: 2, has_file: false },
	{ season_number: 3, has_file: true },
	{ season_number: 0, has_file: true },
];

describe("anime season downloads", () => {
	beforeEach(() => granted.clear());

	test("lists the seasons with a file, an episode without a season in season 1", () => {
		expect(animeDownloadSeasons(EPISODES)).toEqual([0, 1, 3]);
		expect(animeDownloadSeasons([])).toEqual([]);
	});

	test("shows a download button per season for accounts that may download anime", () => {
		granted.add("playback.download_device");
		granted.add("anime.play");
		render(
			<AnimeSeasonDownloads
				animeId={7}
				animeTitle="Frieren"
				episodes={EPISODES}
			/>,
		);
		expect(
			screen.getByRole("button", {
				name: "Download Frieren Specials to this device",
			}),
		).toBeTruthy();
		expect(
			screen.getByRole("button", {
				name: "Download Frieren Season 1 to this device",
			}),
		).toBeTruthy();
		expect(
			screen.getByRole("button", {
				name: "Download Frieren Season 3 to this device",
			}),
		).toBeTruthy();
		expect(screen.queryByText("Season 2")).toBeNull();
	});

	test("shows nothing without the device download permission", () => {
		granted.add("anime.play");
		const { container } = render(
			<AnimeSeasonDownloads
				animeId={7}
				animeTitle="Frieren"
				episodes={EPISODES}
			/>,
		);
		expect(container.innerHTML).toBe("");
	});
});
