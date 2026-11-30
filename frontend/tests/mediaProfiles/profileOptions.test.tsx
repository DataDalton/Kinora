import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, test, vi } from "vitest";
import { api } from "@/lib/api";
import MoviesGroup from "@/app/media-profiles/components/groups/MoviesGroup";
import FileOutputGroup from "@/app/media-profiles/components/groups/FileOutputGroup";
import TVShowsGroup from "@/app/media-profiles/components/groups/TVShowsGroup";
import MusicGroup from "@/app/media-profiles/components/groups/MusicGroup";
import Validation from "@/app/media-profiles/components/Profile/Validation";
import {
	EMPTY_PROFILE_OPTIONS,
	type ProfileOptions,
	useProfileOptions,
} from "@/app/media-profiles/components/profileOptions";
import type { MediaProfileFormData } from "@/app/media-profiles/components/types";
import { createDefaultFormData } from "@/app/media-profiles/components/constants";
import { renderWithClient } from "../renderWithClient";

vi.mock("@/lib/api", () => ({ api: { get: vi.fn(), put: vi.fn() } }));
vi.mock("next/link", () => ({
	default: ({ children, href }: { children: unknown; href: string }) => (
		<a href={href}>{children as never}</a>
	),
}));

// Values no hard coded list in the frontend holds, so any of them on screen came from the API.
const OPTIONS: ProfileOptions = {
	resolutions: ["2160p", "1080p", "Res-From-Api"],
	sources: ["WEB-DL", "Source-From-Api"],
	codecs: ["HEVC", "Codec-From-Api"],
	audio_codecs: ["EAC3", "Audio-From-Api"],
	audio_channels: ["5.1", "Channels-From-Api"],
	hdr_formats: ["DV HDR", "Hdr-From-Api"],
	editions: ["IMAX", "Edition-From-Api"],
	default_resolutions: ["1080p"],
	profile_defaults: {
		...EMPTY_PROFILE_OPTIONS.profile_defaults,
		repack_policy: "prefer",
		search_timeout: 77,
		safety_template: "Template-From-Api",
		season_pack_preference: "Pack-From-Api",
	},
	profile_choices: {
		...EMPTY_PROFILE_OPTIONS.profile_choices,
		validation_mode: [
			{
				value: "allowlist",
				label: "Mode-From-Api",
				description: "Mode-Description-From-Api",
			},
			{ value: "blocklist", label: "Blocklist", description: "" },
		],
		season_pack_preference: [
			{
				value: "Pack-From-Api",
				label: "Pack-Label-From-Api",
				description: "Pack-Description-From-Api",
			},
		],
	},
	fallback_safety_template: "open",
	music_quality: {
		tiers: [
			{
				value: "tier_a",
				label: "Tier-A-From-Api",
				description: "Tier-A-Description",
				group: "Group-From-Api",
			},
		],
		groups: ["Group-From-Api"],
		default_tiers: ["tier_a"],
	},
	naming_tokens: {
		...EMPTY_PROFILE_OPTIONS.naming_tokens,
		movie: [
			{
				token: "{Token-From-Api}",
				description: "Token-Description-From-Api",
				example: "Token-Example-From-Api",
			},
		],
	},
	naming_defaults: {
		...EMPTY_PROFILE_OPTIONS.naming_defaults,
		movie_folder_format: "Movie-Folder-From-Api",
		show_folder_format: "Show-Folder-From-Api/Season {Season:00}",
	},
	naming_presets: {
		...EMPTY_PROFILE_OPTIONS.naming_presets,
		movie: [
			{
				name: "Preset-From-Api",
				folder: "Preset-Folder-From-Api",
				file: "Preset-File-From-Api",
			},
		],
	},
	default_indexers: {
		movie: ["YTS", "Builtin-From-Api"],
		show: [],
		anime: [],
		music: [],
	},
	extensions: {
		fixed_never_import: [".exe", ".fixed-from-api"],
		default_never_import: [".nfo", ".never-from-api"],
		default_forbidden: [".exe", ".forbidden-from-api"],
		default_allowed: {
			movie: [".mkv", ".movie-from-api"],
			show: [".mkv"],
			anime: [".mkv"],
			music: [".flac"],
		},
	},
};

const get = vi.mocked(api.get);

beforeEach(() => {
	get.mockReset();
	get.mockImplementation(async (url: string) => {
		if (url === "/media-profiles/options") return { data: OPTIONS };
		if (url === "/indexers/names")
			return { data: [{ name: "YTS" }, { name: "Custom-Indexer" }] };
		throw new Error(`unexpected request ${url}`);
	});
});

// A form whose list fields all start empty and whose other fields read as unset.
function makeForm(fields: Partial<MediaProfileFormData> = {}) {
	const base: Record<string, unknown> = {
		name: "Test",
		movie_resolutions: [],
		movie_codecs: [],
		movie_sources: [],
		movie_audio_codecs: [],
		movie_audio_channels: [],
		movie_hdr_formats: [],
		movie_editions: [],
		movie_indexers: [],
		never_import_extensions: [],
		forbidden_extensions: [],
		movie_allowed_extensions: [],
		show_allowed_extensions: [],
		anime_allowed_extensions: [],
		music_allowed_extensions: [],
		validation_enabled: true,
		validation_mode: "allowlist",
		validation_failure_action: "pause_notify",
		movie_folder_format: "",
		movie_naming_format: "",
		...fields,
	};
	return base as unknown as MediaProfileFormData;
}

function section(label: string) {
	const heading = screen.getByText(label, { selector: "label" });
	return heading.closest(".space-y-4") as HTMLElement;
}

function itemNames(container: HTMLElement) {
	return within(container)
		.getAllByRole("button")
		.map((button) => button.querySelector(".font-semibold")?.textContent);
}

function Probe() {
	const { options, loaded } = useProfileOptions();
	return <div data-loaded={String(loaded)}>{options.codecs.join(",")}</div>;
}

describe("useProfileOptions", () => {
	test("starts from the empty lists and switches to the API lists", async () => {
		const { container } = renderWithClient(<Probe />);
		const probe = container.firstElementChild as HTMLElement;
		expect(probe.getAttribute("data-loaded")).toBe("false");
		expect(probe.textContent).toBe(EMPTY_PROFILE_OPTIONS.codecs.join(","));
		await waitFor(() =>
			expect(probe.getAttribute("data-loaded")).toBe("true"),
		);
		expect(probe.textContent).toBe("HEVC,Codec-From-Api");
		expect(get).toHaveBeenCalledWith("/media-profiles/options");
	});

	test("asks the API once for every component that reads the options", async () => {
		renderWithClient(
			<>
				<Probe />
				<Probe />
			</>,
		);
		await waitFor(() =>
			expect(screen.getAllByText("HEVC,Codec-From-Api")).toHaveLength(2),
		);
		expect(
			get.mock.calls.filter(([url]) => url === "/media-profiles/options"),
		).toHaveLength(1);
	});
});

describe("MoviesGroup quality options", () => {
	test("every quality list shows the API values in the API order", async () => {
		renderWithClient(
			<MoviesGroup
				formData={makeForm()}
				setFormData={vi.fn()}
				activeTab="quality"
			/>,
		);
		await screen.findByText("Codec-From-Api");
		const expected: [string, string[]][] = [
			["Resolutions", OPTIONS.resolutions],
			["Video Codecs", OPTIONS.codecs],
			["Sources", OPTIONS.sources],
			["Audio Codecs", OPTIONS.audio_codecs],
			["Audio Channels", OPTIONS.audio_channels],
			["HDR Formats", OPTIONS.hdr_formats],
			["Special Editions", OPTIONS.editions],
		];
		for (const [label, values] of expected)
			expect(itemNames(section(label)), label).toEqual(values);
	});

	test("picking an API value puts it in the profile field", async () => {
		const setFormData = vi.fn();
		renderWithClient(
			<MoviesGroup
				formData={makeForm({ movie_codecs: ["HEVC"] })}
				setFormData={setFormData}
				activeTab="quality"
			/>,
		);
		fireEvent.click(await screen.findByText("Codec-From-Api"));
		expect(setFormData.mock.calls[0][0].movie_codecs).toEqual([
			"HEVC",
			"Codec-From-Api",
		]);
	});

	test("the indexer list puts the API defaults first, then other enabled indexers", async () => {
		renderWithClient(
			<MoviesGroup
				formData={makeForm()}
				setFormData={vi.fn()}
				activeTab="indexers"
			/>,
		);
		await screen.findByText("Custom-Indexer");
		const names = screen
			.getAllByRole("button")
			.map((button) => button.textContent);
		expect(names).toEqual(["YTS", "Builtin-From-Api", "Custom-Indexer"]);
		expect(get).toHaveBeenCalledWith("/indexers/names", {
			params: { media_type: "movie" },
		});
	});
});

describe("FileOutputGroup never import lists", () => {
	test("shows the fixed entries from the API", async () => {
		renderWithClient(
			<FileOutputGroup formData={makeForm()} setFormData={vi.fn()} />,
		);
		expect(await screen.findByText(".fixed-from-api")).toBeTruthy();
	});

	test("Reset to defaults takes the API default list", async () => {
		const setFormData = vi.fn();
		renderWithClient(
			<FileOutputGroup
				formData={makeForm({ never_import_extensions: [".srt"] })}
				setFormData={setFormData}
			/>,
		);
		await screen.findByText(".fixed-from-api");
		fireEvent.click(
			screen.getByRole("button", { name: "Reset to defaults" }),
		);
		expect(setFormData.mock.calls[0][0].never_import_extensions).toEqual(
			OPTIONS.extensions.default_never_import,
		);
	});

	test("an extension on the fixed list is not added again", async () => {
		const setFormData = vi.fn();
		renderWithClient(
			<FileOutputGroup formData={makeForm()} setFormData={setFormData} />,
		);
		await screen.findByText(".fixed-from-api");
		const input = screen.getByPlaceholderText("e.g., .rar");
		fireEvent.change(input, { target: { value: "FIXED-FROM-API" } });
		fireEvent.keyDown(input, { key: "Enter" });
		expect(setFormData).not.toHaveBeenCalled();
		fireEvent.change(input, { target: { value: "iso" } });
		fireEvent.keyDown(input, { key: "Enter" });
		expect(setFormData.mock.calls[0][0].never_import_extensions).toEqual([
			".iso",
		]);
	});
});

describe("Validation extension defaults", () => {
	test("the always blocked list comes from the API", async () => {
		renderWithClient(
			<Validation formData={makeForm()} setFormData={vi.fn()} />,
		);
		expect(await screen.findByText(".fixed-from-api")).toBeTruthy();
	});

	test("resetting the movie allowlist takes the API default", async () => {
		const setFormData = vi.fn();
		renderWithClient(
			<Validation formData={makeForm()} setFormData={setFormData} />,
		);
		await screen.findByText(".fixed-from-api");
		fireEvent.click(screen.getAllByRole("button", { name: "Reset" })[0]);
		expect(setFormData.mock.calls[0][0].movie_allowed_extensions).toEqual(
			OPTIONS.extensions.default_allowed.movie,
		);
	});

	test("resetting the blocklist takes the API forbidden default", async () => {
		const setFormData = vi.fn();
		renderWithClient(
			<Validation
				formData={makeForm({ validation_mode: "blocklist" })}
				setFormData={setFormData}
			/>,
		);
		await screen.findByText(".fixed-from-api");
		fireEvent.click(
			screen.getByRole("button", { name: "Reset to defaults" }),
		);
		expect(setFormData.mock.calls[0][0].forbidden_extensions).toEqual(
			OPTIONS.extensions.default_forbidden,
		);
	});
});

describe("Profile defaults and choices from the API", () => {
	test("a new profile takes every single value default from the API", () => {
		const form = createDefaultFormData("en", OPTIONS);
		expect(form.search_timeout).toBe(77);
		expect(form.safety_template).toBe("Template-From-Api");
		expect(form.repack_policy).toBe("prefer");
		expect(form.music_quality_tiers).toEqual(["tier_a"]);
	});

	test("validation modes show the API labels and descriptions", async () => {
		renderWithClient(
			<Validation formData={makeForm()} setFormData={vi.fn()} />,
		);
		expect(await screen.findByText("Mode-From-Api")).toBeTruthy();
		expect(screen.getByText("Mode-Description-From-Api")).toBeTruthy();
	});

	test("season pack choices come from the API", async () => {
		const setFormData = vi.fn();
		renderWithClient(
			<TVShowsGroup
				formData={makeForm({ season_pack_preference: "Pack-From-Api" })}
				setFormData={setFormData}
				activeTab="options"
			/>,
		);
		fireEvent.click(
			await screen.findByRole("button", { name: "Pack-Label-From-Api" }),
		);
		expect(setFormData.mock.calls[0][0].season_pack_preference).toBe(
			"Pack-From-Api",
		);
		expect(screen.getByText("Pack-Description-From-Api")).toBeTruthy();
	});

	test("music tiers and their groups come from the API", async () => {
		renderWithClient(
			<MusicGroup
				formData={makeForm({ music_quality_tiers: [] })}
				setFormData={vi.fn()}
				activeTab="quality"
			/>,
		);
		expect(await screen.findByText("Group-From-Api")).toBeTruthy();
		expect(screen.getByText("Tier-A-From-Api")).toBeTruthy();
	});
});

describe("Naming from the API", () => {
	test("movie presets come from the API and apply both formats", async () => {
		const setFormData = vi.fn();
		renderWithClient(
			<MoviesGroup
				formData={makeForm()}
				setFormData={setFormData}
				activeTab="naming"
			/>,
		);
		fireEvent.click(
			screen.getAllByRole("button", { name: "Open Builder" })[0],
		);
		const preset = await screen.findByRole("button", {
			name: "Preset-From-Api",
		});
		fireEvent.click(preset);
		const saved = setFormData.mock.calls.at(-1)![0];
		expect(saved.movie_folder_format).toBe("Preset-Folder-From-Api");
		expect(saved.movie_naming_format).toBe("Preset-File-From-Api");
	});

	test("the token list comes from the API", async () => {
		const setFormData = vi.fn();
		renderWithClient(
			<MoviesGroup
				formData={makeForm()}
				setFormData={setFormData}
				activeTab="naming"
			/>,
		);
		fireEvent.click(
			screen.getAllByRole("button", { name: "Open Builder" })[0],
		);
		const token = await screen.findByText("{Token-From-Api}");
		expect(screen.getByText("Token-Description-From-Api")).toBeTruthy();
		expect(screen.queryByText("{Movie TitleThe}")).toBeNull();
		fireEvent.click(token);
		const saved = setFormData.mock.calls.at(-1)![0];
		expect(saved.movie_folder_format + saved.movie_naming_format).toBe(
			"{Token-From-Api}",
		);
	});

	test("a new profile takes the API naming defaults", () => {
		const form = createDefaultFormData("en", OPTIONS);
		expect(form.movie_folder_format).toBe("Movie-Folder-From-Api");
		expect(form.show_folder_format).toBe(
			"Show-Folder-From-Api/Season {Season:00}",
		);
	});
});
