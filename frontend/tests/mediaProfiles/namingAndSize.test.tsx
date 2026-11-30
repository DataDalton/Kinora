import { screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import { api } from "@/lib/api";
import MoviesGroup from "@/app/media-profiles/components/groups/MoviesGroup";
import TVShowsGroup from "@/app/media-profiles/components/groups/TVShowsGroup";
import AnimeGroup from "@/app/media-profiles/components/groups/AnimeGroup";
import MusicGroup from "@/app/media-profiles/components/groups/MusicGroup";
import { EMPTY_PROFILE_OPTIONS } from "@/app/media-profiles/components/profileOptions";
import type { MediaProfileFormData } from "@/app/media-profiles/components/types";
import { createDefaultFormData } from "@/app/media-profiles/components/constants";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => ({
	api: { get: vi.fn(), put: vi.fn(), post: vi.fn() },
}));

function makeForm(fields: Partial<MediaProfileFormData> = {}) {
	return {
		...createDefaultFormData("en", EMPTY_PROFILE_OPTIONS),
		...fields,
	} as MediaProfileFormData;
}

beforeEach(() => {
	vi.mocked(api.get).mockReset();
	vi.mocked(api.post).mockReset();
	vi.mocked(api.get).mockImplementation(async (url: string) => {
		if (url === "/media-profiles/options")
			return { data: EMPTY_PROFILE_OPTIONS };
		return { data: [] };
	});
	vi.mocked(api.post).mockResolvedValue({
		data: { folder: "", file: "", unknown_tokens: [] },
	});
});

describe("Music naming previews", () => {
	test("each format field previews its own format", async () => {
		renderWithClient(
			<MusicGroup
				formData={makeForm({
					music_artist_folder_format: "Artist-Format",
					music_album_folder_format: "Album-Format",
					music_track_naming_format: "Track-Format",
					music_multi_disc_format: "Disc-Format",
				})}
				setFormData={vi.fn()}
				activeTab="naming"
			/>,
		);
		await waitFor(() =>
			expect(vi.mocked(api.post).mock.calls.length).toBe(4),
		);
		const payloads = vi
			.mocked(api.post)
			.mock.calls.map((call) => call[1] as Record<string, unknown>);
		expect(payloads[0].folder_format).toBe("Artist-Format");
		expect(payloads[0].naming_format).toBeUndefined();
		expect(payloads[1].folder_format).toBe("Album-Format");
		expect(payloads[2].naming_format).toBe("Track-Format");
		expect(payloads[3].naming_format).toBe("Disc-Format");
	});
});

describe("Size limits", () => {
	test.each([
		["movies", MoviesGroup, "per movie"],
		["TV shows", TVShowsGroup, "per TV episode"],
		["anime", AnimeGroup, "per anime episode"],
	])("%s use the shared labels", async (_name, Group, perItem) => {
		renderWithClient(
			<Group
				formData={makeForm()}
				setFormData={vi.fn()}
				activeTab="size"
			/>,
		);
		expect(await screen.findByText("Minimum Size")).toBeTruthy();
		expect(screen.getByText("Maximum Size")).toBeTruthy();
		expect(screen.getByText(`Minimum file size ${perItem}`)).toBeTruthy();
		expect(screen.getByText(`Maximum file size ${perItem}`)).toBeTruthy();
	});
});
