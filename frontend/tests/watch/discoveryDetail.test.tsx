import { fireEvent, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import WatchDetailView from "@/components/watch/WatchDetailView";
import { renderWithClient } from "../renderWithClient";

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
const post = vi.mocked(api.post);
const put = vi.mocked(api.put);

const show = {
	mediaType: "show",
	id: 3,
	title: "Night Shift",
	overview: null,
	year: 2020,
	runtime: 42,
	genres: [],
	keywords: [],
	certification: null,
	rating: null,
	backdropPath: null,
	posterPath: null,
	logoPath: null,
	trailerKey: null,
	topCast: [
		{ id: 31, name: "Ada Stone", character: "Nurse", profilePath: null },
		{ id: null, name: "Uncredited", character: null, profilePath: null },
	],
	directors: [],
	studios: [],
	seasons: [],
	tracks: [],
	artist: null,
	progress: null,
	next: null,
	collections: [],
	playable: true,
	inLibrary: true,
};

const plan = {
	seriesType: "show",
	seriesId: 3,
	title: "Night Shift",
	posterPath: null,
	backdropPath: null,
	premiere: { date: "2027-03-04", season: 2, episode: 1 },
	targetDate: "2027-03-04",
	daysLeft: 92,
	episodesLeft: 10,
	missingFiles: 0,
	perDay: 1,
	dueToday: 0,
	watchedToday: 0,
	nextEpisodes: [],
	done: false,
	planned: false,
};

const similar = {
	items: [
		{
			mediaType: "show",
			id: 8,
			title: "Day Shift",
			subtitle: null,
			year: 2022,
			posterPath: null,
			backdropPath: null,
			stillPath: null,
			progress: null,
			playable: true,
			badge: null,
		},
	],
};

beforeEach(() => {
	get.mockReset();
	post.mockReset();
	put.mockReset();
	get.mockImplementation(async (url: string) => {
		if (url === "/watch/item/show/3") return { data: show };
		if (url === "/watch/later/state") return { data: { listed: false } };
		if (url === "/watch/catchup/show/3") return { data: plan };
		if (url === "/watch/similar/show/3") return { data: similar };
		return { data: {} };
	});
});

describe("Discovery on the detail page", () => {
	test("links cast to person pages and shows titles like this one", async () => {
		renderWithClient(<WatchDetailView mediaType="show" id={3} />);
		const person = await screen.findByRole("link", { name: /Ada Stone/ });
		expect(person.getAttribute("href")).toBe("/watch/people/tmdb/31");
		expect(screen.queryByRole("link", { name: /Uncredited/ })).toBeNull();
		expect(
			await screen.findByRole("link", { name: /Day Shift/ }),
		).toBeTruthy();
	});

	test("adds the show to Up Later and plans a catch-up before the premiere", async () => {
		post.mockResolvedValue({ data: { id: 1, added: true } });
		put.mockResolvedValue({ data: { ...plan, planned: true } });
		renderWithClient(<WatchDetailView mediaType="show" id={3} />);
		const later = await screen.findByRole("button", {
			name: "Add Night Shift to Up Later",
		});
		await waitFor(() =>
			expect((later as HTMLButtonElement).disabled).toBe(false),
		);
		fireEvent.click(later);
		await waitFor(() =>
			expect(post).toHaveBeenCalledWith("/watch/later", {
				mediaType: "show",
				id: 3,
				title: "Night Shift",
			}),
		);
		expect(await screen.findByText(/10 episodes left/)).toBeTruthy();
		fireEvent.click(screen.getByRole("button", { name: "Plan catch-up" }));
		await waitFor(() =>
			expect(put).toHaveBeenCalledWith("/watch/catchup/show/3", {
				targetDate: "2027-03-04",
			}),
		);
		expect(
			await screen.findByRole("button", { name: "Update plan" }),
		).toBeTruthy();
	});
});
