import { fireEvent, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import WatchDetailView from "@/components/watch/WatchDetailView";
import { groupExtras } from "@/components/watch/DetailExtras";
import type { WatchExtra } from "@/lib/api/watch";
import { renderWithClient } from "../renderWithClient";
import { REBELS_DETAIL } from "./rebelsDetail";

vi.mock("@/lib/api", () => {
	const client = {
		get: vi.fn(),
		post: vi.fn(),
		put: vi.fn(),
		patch: vi.fn(),
		delete: vi.fn(),
	};
	return { default: client, api: client };
});
vi.mock("next/navigation", () => ({
	useRouter: () => ({ push: vi.fn(), replace: vi.fn(), back: vi.fn() }),
	usePathname: () => "/watch",
}));
vi.mock("@/components/player/MusicPlayerContext", () => ({
	useMusicPlayer: () => ({ playQueue: vi.fn(), current: null }),
	useMusicProgress: () => ({ position: 0, duration: 0 }),
}));
vi.mock("@/components/toast/ToastProvider", () => ({
	useToast: () => ({ success: vi.fn(), error: vi.fn(), info: vi.fn() }),
}));
vi.mock("@/contexts/PermissionContext", () => ({
	usePermissions: () => ({ hasPermission: () => false }),
}));

const get = vi.mocked(api.get);

function extra(
	id: number,
	kind: WatchExtra["kind"],
	title: string,
	seasonNumber: number | null = null,
	durationSeconds: number | null = 150,
): WatchExtra {
	return {
		id,
		kind,
		title,
		seasonNumber,
		durationSeconds,
		thumbnailUrl: null,
	};
}

const movie = {
	title: "Night Train",
	overview: "A sleeper car, one night, six strangers.",
	year: 2021,
	runtime: 112,
	backdropPath: "/backdrop.jpg",
	posterPath: "/poster.jpg",
	trailerKey: "abc123",
	playable: true,
	inLibrary: true,
};

function answer(data: object) {
	get.mockImplementation(async (url: string) =>
		url.startsWith("/watch/item/") ? { data } : { data: [] },
	);
}

beforeEach(() => {
	get.mockReset();
	vi.mocked(api.post).mockResolvedValue({ data: undefined });
});

describe("Extras on the Watch detail page", () => {
	test("lists the extras by kind under one Extras section, each playing on click", async () => {
		answer({
			...movie,
			extras: [
				extra(31, "trailer", "Teaser"),
				extra(32, "featurette", "The Sound"),
				extra(33, "featurette", "The Look", null, null),
				extra(34, "behindTheScenes", "Building the train"),
				extra(35, "deletedScene", "Alternate ending"),
			],
			trailerExtraId: 31,
		});
		renderWithClient(<WatchDetailView mediaType="movie" id={7} />);
		const section = await screen.findByRole("region", { name: "Extras" });
		const headings = within(section)
			.getAllByRole("heading")
			.map((heading) => heading.textContent);
		expect(headings).toEqual([
			"Extras",
			"Trailers",
			"Featurettes",
			"Behind the scenes",
			"Deleted scenes",
		]);
		expect(
			within(section)
				.getByRole("link", { name: "Play The Sound" })
				.getAttribute("href"),
		).toBe("/play/extra/32");
		expect(within(section).getAllByText("2m 30s").length).toBe(4);
	});

	test("the Trailer button plays the local trailer before the online one", async () => {
		answer({
			...movie,
			extras: [extra(31, "trailer", "Teaser")],
			trailerExtraId: 31,
		});
		renderWithClient(<WatchDetailView mediaType="movie" id={7} />);
		await screen.findByRole("heading", { name: "Night Train" });
		const trailer = screen.getByRole("link", { name: "Trailer" });
		expect(trailer.getAttribute("href")).toBe("/play/extra/31");
	});

	test("without extras the section is hidden and the Trailer button opens the online trailer", async () => {
		answer({ ...movie, extras: [], trailerExtraId: null });
		renderWithClient(<WatchDetailView mediaType="movie" id={7} />);
		await screen.findByRole("heading", { name: "Night Train" });
		expect(screen.queryByRole("region", { name: "Extras" })).toBeNull();
		expect(screen.getByRole("button", { name: "Trailer" })).toBeTruthy();
	});

	test("season extras group under their season after the title's own", () => {
		const groups = groupExtras([
			extra(1, "interview", "Cast"),
			extra(2, "behindTheScenes", "Making of the pilot", 1),
			extra(3, "deletedScene", "Cut scene", 2),
			extra(4, "other", "Gag reel"),
			extra(5, "featurette", "Specials look", 0),
		]);
		expect(groups.map((group) => group.heading)).toEqual([
			"Interviews",
			"Other extras",
			"Specials",
			"Season 1",
			"Season 2",
		]);
		expect(groups[3].extras.map((entry) => entry.id)).toEqual([2]);
	});

	test("subfolders of an extras folder become groups under their own name", () => {
		const groups = groupExtras([
			{ ...extra(1, "featurette", "Guide"), group: null },
			{
				...extra(2, "featurette", "Entanglement"),
				group: "Animated Shorts",
			},
			{
				...extra(3, "featurette", "Inside Empire Day"),
				group: "Rebels Recon",
			},
			{
				...extra(4, "featurette", "Art Attack"),
				group: "Animated Shorts",
			},
			{ ...extra(5, "deletedScene", "Cut", 2), group: "Workprint" },
			extra(6, "deletedScene", "Other cut", 2),
		]);
		expect(groups.map((group) => group.heading)).toEqual([
			"Featurettes",
			"Animated Shorts",
			"Rebels Recon",
			"Season 2",
			"Workprint (Season 2)",
		]);
		expect(groups[1].extras.map((entry) => entry.id)).toEqual([2, 4]);
	});

	test("the Rebels release lists its featurettes and Rebels Recon, and each episode's menu plays its Recon", async () => {
		answer(REBELS_DETAIL);
		renderWithClient(<WatchDetailView mediaType="show" id={9} />);
		const section = await screen.findByRole("region", { name: "Extras" });
		const headings = within(section)
			.getAllByRole("heading")
			.map((heading) => heading.textContent);
		expect(headings).toEqual(["Extras", "Featurettes", "Rebels Recon"]);
		expect(
			within(section).queryByRole("link", {
				name: "Play Spark of Rebellion - Part 1",
			}),
		).toBeNull();
		expect(
			within(section)
				.getByRole("link", { name: "Play Inside Droids in Distress" })
				.getAttribute("href"),
		).toBe("/play/extra/511");
		fireEvent.click(
			screen.getByRole("button", {
				name: "More for episode 1, Droids in Distress",
			}),
		);
		const entry = await screen.findByRole("menuitem", {
			name: "Rebels Recon, Inside Droids in Distress",
		});
		expect(entry.getAttribute("href")).toBe("/play/extra/511");
	});
});
