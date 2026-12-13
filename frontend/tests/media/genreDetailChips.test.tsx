import { screen } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import MovieDetailPage from "@/app/movies/[id]/page";
import ShowDetailPage from "@/app/shows/[id]/page";
import AnimeDetailPage from "@/app/anime/[id]/page";
import ArtistDetailPage from "@/app/music/artist/[id]/page";
import AlbumDetailPage from "@/app/music/album/[id]/page";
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
	useParams: () => ({ id: "7" }),
	useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
	usePathname: () => "/",
}));
vi.mock("next/image", () => ({
	default: ({ alt }: { alt: string }) => <span>{alt}</span>,
}));
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({
		isAdmin: false,
		hasPermission: () => false,
		canManage: () => false,
		canDownload: () => false,
	}),
}));
// Panels with requests and state of their own are left out, the chips are what is checked.
vi.mock("@/components/InteractiveSearchModal", () => ({ default: () => null }));
vi.mock("@/components/ManualImportModal", () => ({ default: () => null }));
vi.mock("@/components/MonitoringOptionsDropdown", () => ({
	default: () => null,
}));
vi.mock("@/components/DownloadHistoryPanel", () => ({ default: () => null }));
vi.mock("@/components/MeshHintsPanel", () => ({ default: () => null }));
vi.mock("@/components/FileQualityInfo", () => ({ default: () => null }));
vi.mock("@/components/TagsEditor", () => ({ default: () => null }));
vi.mock("@/components/CastCrewSection", () => ({ default: () => null }));
vi.mock("@/components/SeasonEpisodeList", () => ({ default: () => null }));
vi.mock("@/components/toast/ToastProvider", () => ({
	useToast: () => ({ success: vi.fn(), error: vi.fn() }),
}));

const get = vi.mocked(api.get);

const KEYWORDS = Array.from({ length: 14 }, (_, index) => `theme ${index}`);

const ITEMS: Record<string, unknown> = {
	"/movies/7": {
		id: 7,
		title: "Chip Movie",
		genres: ["Action", "Science Fiction"],
		keywords: KEYWORDS,
		status: "wanted",
		monitored: true,
		has_file: false,
		tags: [],
	},
	"/shows/7": {
		id: 7,
		title: "Chip Show",
		genres: ["Drama"],
		keywords: ["new mexico"],
		status: "wanted",
		monitored: true,
		networks: [],
		tags: [],
	},
	"/anime/7": {
		id: 7,
		title: "Chip Anime",
		genres: [{ name: "Fantasy" }],
		keywords: ["Military"],
		studios: [],
		status: "wanted",
		monitored: true,
		has_file: false,
		tags: [],
	},
	"/music/artists/7": {
		id: 7,
		name: "Chip Artist",
		genres: [{ name: "Synthwave" }],
		nb_album: 1,
		nb_fan: 5,
		monitored: true,
		upgrade_allowed: null,
		deezer_id: 70,
	},
	"/music/albums/7": {
		id: 7,
		title: "Chip Album",
		genres: [{ id: 1, name: "Pop" }],
		artist_id: 3,
		artist_name: "Someone",
		nb_tracks: 1,
		duration: 60,
		status: "wanted",
		monitored: true,
		has_file: false,
	},
};

beforeEach(() => {
	get.mockReset();
	get.mockImplementation(async (url: string) => {
		if (url in ITEMS) return { data: ITEMS[url] };
		if (url.endsWith("/seasons")) return { data: { seasons: [] } };
		return { data: [] };
	});
});

function hrefOf(name: string) {
	return screen.getByRole("link", { name }).getAttribute("href");
}

describe("detail page genre chips", () => {
	test("movie genres link to the filtered movie list with themes below", async () => {
		renderWithClient(<MovieDetailPage />);
		await screen.findByRole("link", { name: "Action" });
		expect(hrefOf("Action")).toBe("/movies?genre=Action");
		expect(hrefOf("Science Fiction")).toBe("/movies?genre=Science+Fiction");
		const themes = screen.getByLabelText("Themes");
		expect(themes.children).toHaveLength(12);
		expect(themes.textContent).toContain("theme 0");
		expect(themes.textContent).not.toContain("theme 13");
	});

	test("show genres link to the filtered show list", async () => {
		renderWithClient(<ShowDetailPage />);
		await screen.findByRole("link", { name: "Drama" });
		expect(hrefOf("Drama")).toBe("/shows?genre=Drama");
		expect(screen.getByLabelText("Themes").textContent).toContain(
			"new mexico",
		);
	});

	test("anime genres link to the filtered anime list", async () => {
		renderWithClient(<AnimeDetailPage />);
		await screen.findByRole("link", { name: "Fantasy" });
		expect(hrefOf("Fantasy")).toBe("/anime?genre=Fantasy");
		expect(screen.getByLabelText("Themes").textContent).toContain(
			"Military",
		);
	});

	test("artist genres link to the filtered music list", async () => {
		renderWithClient(<ArtistDetailPage />);
		await screen.findByRole("link", { name: "Synthwave" });
		expect(hrefOf("Synthwave")).toBe("/music?genre=Synthwave");
	});

	test("album genres link to the albums view of the music list", async () => {
		renderWithClient(<AlbumDetailPage />);
		await screen.findByRole("link", { name: "Pop" });
		expect(hrefOf("Pop")).toBe("/music?view=albums&genre=Pop");
	});
});
