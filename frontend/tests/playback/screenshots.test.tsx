import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import api from "@/lib/api";
import ScreenshotsGallery from "@/components/ScreenshotsGallery";
import {
	normalizeScreenshot,
	screenshotFileName,
	screenshotImageUrl,
	takeScreenshot,
} from "@/lib/api/screenshots";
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
const toastError = vi.fn();
vi.mock("@/components/toast/ToastProvider", () => ({
	useToast: () => ({ success: vi.fn(), error: toastError }),
}));

const get = vi.mocked(api.get);
const post = vi.mocked(api.post);
const remove = vi.mocked(api.delete);

const SHOTS = [
	{
		id: 4,
		mediaType: "movie",
		mediaId: 9,
		title: "Heat",
		position: 3725,
		width: 3840,
		height: 2160,
		withSubtitles: true,
		createdAt: "2026-12-01T10:00:00Z",
		imageUrl: "/screenshots/4/image",
	},
	{
		id: 3,
		mediaType: "episode",
		mediaId: 2,
		title: "Andor S01E03",
		position: 61,
		width: 1920,
		height: 1080,
		withSubtitles: false,
		createdAt: "2026-11-30T10:00:00Z",
		imageUrl: "/screenshots/3/image",
	},
];

beforeEach(() => {
	get.mockReset();
	post.mockReset();
	remove.mockReset();
	toastError.mockReset();
});

describe("screenshot api", () => {
	test("takes a screenshot at the position with or without subtitles", async () => {
		post.mockResolvedValue({ data: SHOTS[0] });
		const shot = await takeScreenshot("s1", 12.5, true);
		expect(post).toHaveBeenCalledWith("/playback/sessions/s1/screenshot", {
			position: 12.5,
			subtitles: true,
		});
		expect(shot.title).toBe("Heat");
	});

	test("names the showing subtitle stream when subtitles are drawn in", async () => {
		post.mockResolvedValue({ data: SHOTS[0] });
		await takeScreenshot("s1", 3, true, 5);
		expect(post).toHaveBeenLastCalledWith(
			"/playback/sessions/s1/screenshot",
			{ position: 3, subtitles: true, subtitleIndex: 5 },
		);
		await takeScreenshot("s1", 3, false, 5);
		expect(post).toHaveBeenLastCalledWith(
			"/playback/sessions/s1/screenshot",
			{ position: 3, subtitles: false },
		);
	});

	test("the signed image link moves onto the API base", () => {
		const shot = normalizeScreenshot({
			...SHOTS[0],
			imageUrl: "/api/v1/screenshots/4/image?t=abc",
		});
		const client = api as unknown as { defaults?: { baseURL?: string } };
		client.defaults = { baseURL: "http://localhost:8000/api/v1/" };
		expect(screenshotImageUrl(shot)).toBe(
			"http://localhost:8000/api/v1/screenshots/4/image?t=abc",
		);
		client.defaults = { baseURL: "/api/v1" };
		expect(screenshotImageUrl(shot)).toBe(
			"/api/v1/screenshots/4/image?t=abc",
		);
		delete client.defaults;
	});

	test("file names carry the title and the time", () => {
		const shot = normalizeScreenshot(SHOTS[0]);
		expect(screenshotFileName(shot, "image/jpeg")).toBe(
			"Heat 01-02-05.jpg",
		);
		expect(
			screenshotFileName({ ...shot, title: "A/B: C" }, "image/png"),
		).toBe("A B C 01-02-05.png");
	});
});

describe("screenshots page", () => {
	test("lists, opens and deletes screenshots", async () => {
		get.mockResolvedValue({ data: { screenshots: SHOTS, more: false } });
		remove.mockResolvedValue({ data: null });
		renderWithClient(<ScreenshotsGallery />);
		expect(await screen.findByText("Heat")).toBeTruthy();
		expect(screen.getByText("Andor S01E03")).toBeTruthy();
		expect(get).toHaveBeenCalledWith("/screenshots", {
			params: { offset: 0, limit: 24 },
		});

		fireEvent.click(
			screen.getByRole("button", { name: "Open Heat at 1:02:05" }),
		);
		const viewer = screen.getByRole("dialog", { name: "Heat screenshot" });
		expect(within(viewer).getByText(/3840 × 2160/)).toBeTruthy();
		fireEvent.click(within(viewer).getByRole("button", { name: "Close" }));
		expect(
			screen.queryByRole("dialog", { name: "Heat screenshot" }),
		).toBeNull();

		const cards = screen.getAllByRole("listitem");
		fireEvent.click(
			within(cards[1]).getByRole("button", { name: "Delete" }),
		);
		expect(screen.getByText("Delete this screenshot?")).toBeTruthy();
		fireEvent.click(
			screen.getAllByRole("button", { name: "Delete" }).at(-1)!,
		);
		await waitFor(() =>
			expect(remove).toHaveBeenCalledWith("/screenshots/3"),
		);
	});

	test("an empty list says so", async () => {
		get.mockResolvedValue({ data: [] });
		renderWithClient(<ScreenshotsGallery />);
		expect(await screen.findByText("No screenshots yet")).toBeTruthy();
	});

	test("pages on while the server has more", async () => {
		get.mockResolvedValue({ data: { screenshots: SHOTS, more: true } });
		renderWithClient(<ScreenshotsGallery />);
		expect(await screen.findByText("Page 1 of 2")).toBeTruthy();
		fireEvent.click(screen.getByRole("button", { name: "Next page" }));
		await waitFor(() =>
			expect(get).toHaveBeenLastCalledWith("/screenshots", {
				params: { offset: 24, limit: 24 },
			}),
		);
	});

	test("a failed download shows an error", async () => {
		get.mockImplementation((url: string) =>
			url === "/screenshots"
				? Promise.resolve({ data: { screenshots: SHOTS, more: false } })
				: Promise.reject(new Error("gone")),
		);
		renderWithClient(<ScreenshotsGallery />);
		await screen.findByText("Heat");
		const cards = screen.getAllByRole("listitem");
		fireEvent.click(
			within(cards[0]).getByRole("button", { name: "Download" }),
		);
		await waitFor(() =>
			expect(toastError).toHaveBeenCalledWith(
				"Couldn't download the screenshot",
				expect.anything(),
			),
		);
	});
});
