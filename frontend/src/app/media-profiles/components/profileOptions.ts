import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";

// Naming a new profile starts with, by profile field. Shows and anime use season folders.
export interface NamingDefaults {
	movie_folder_format: string;
	movie_naming_format: string;
	show_folder_format: string;
	show_naming_format: string;
	anime_folder_format: string;
	anime_naming_format: string;
	music_artist_folder_format: string;
	music_album_folder_format: string;
	music_track_naming_format: string;
	music_multi_disc_format: string;
	illegal_char_replacement: string;
	colon_replacement: string;
}

export interface NamingPreset {
	name: string;
	folder: string;
	file: string;
}

export interface MusicNamingPreset {
	name: string;
	format: string;
}

export interface NamingPresets {
	movie: NamingPreset[];
	show: NamingPreset[];
	anime: NamingPreset[];
	music: Record<
		"artist" | "album" | "track" | "multiDisc",
		MusicNamingPreset[]
	>;
}

export type IndexerMediaType = "movie" | "show" | "anime" | "music";

// One value of a single choice setting with the text the editor shows for it.
export interface ProfileChoice {
	value: string;
	label: string;
	description: string;
	example?: string;
}

// Settings whose values come from a fixed list on the backend.
export type ChoiceSetting =
	| "release_group_mode"
	| "regex_mode"
	| "anime_audio_preference"
	| "repack_policy"
	| "upgrade_replace_policy"
	| "search_sort_preference"
	| "season_pack_preference"
	| "validation_mode"
	| "validation_failure_action";

// Single value settings a new profile starts with.
export interface ProfileDefaults {
	upgrade_allowed: boolean;
	upgrade_replace_policy: string;
	repack_policy: string;
	release_group_mode: string;
	regex_mode: string;
	seeder_weight: number;
	size_weight: number;
	recency_weight: number;
	search_sort_preference: string;
	season_pack_preference: string;
	search_timeout: number;
	max_retries: number;
	max_results: number;
	min_seeds: number;
	anime_allow_hardsub: boolean;
	anime_audio_preference: string;
	anime_audio_language: string;
	anime_subtitle_language: string;
	music_embed_lyrics: boolean;
	music_embed_artwork: boolean;
	media_server: string;
	use_hardlinks: boolean;
	import_extra_files: boolean;
	safety_template: string;
	validation_enabled: boolean;
	validation_mode: string;
	validation_failure_action: string;
	seed_then_cleanup: boolean;
}

export interface MusicTier {
	value: string;
	label: string;
	description: string;
	group: string;
}

// A naming token the format builder offers, with a sample of what it renders.
export interface NamingToken {
	token: string;
	description: string;
	example: string;
}

// The values the profile editor offers and the extension lists a new profile starts with.
// The backend builds them from the release parser's own tables, so every option shown is
// one a release can actually carry.
export interface ProfileOptions {
	resolutions: string[];
	sources: string[];
	codecs: string[];
	audio_codecs: string[];
	audio_channels: string[];
	hdr_formats: string[];
	editions: string[];
	default_resolutions: string[];
	profile_defaults: ProfileDefaults;
	profile_choices: Record<ChoiceSetting, ProfileChoice[]>;
	// The template a profile without one is treated as.
	fallback_safety_template: string;
	// Tiers in ascending quality order.
	music_quality: {
		tiers: MusicTier[];
		groups: string[];
		default_tiers: string[];
	};
	naming_defaults: NamingDefaults;
	naming_presets: NamingPresets;
	naming_tokens: Record<IndexerMediaType, NamingToken[]>;
	default_indexers: Record<IndexerMediaType, string[]>;
	extensions: {
		fixed_never_import: string[];
		default_never_import: string[];
		default_forbidden: string[];
		default_allowed: {
			movie: string[];
			show: string[];
			anime: string[];
			music: string[];
		};
	};
}

export const EMPTY_PROFILE_OPTIONS: ProfileOptions = {
	resolutions: [],
	sources: [],
	codecs: [],
	audio_codecs: [],
	audio_channels: [],
	hdr_formats: [],
	editions: [],
	default_resolutions: [],
	profile_defaults: {
		upgrade_allowed: false,
		upgrade_replace_policy: "",
		repack_policy: "",
		release_group_mode: "",
		regex_mode: "",
		seeder_weight: 0,
		size_weight: 0,
		recency_weight: 0,
		search_sort_preference: "",
		season_pack_preference: "",
		search_timeout: 0,
		max_retries: 0,
		max_results: 0,
		min_seeds: 0,
		anime_allow_hardsub: false,
		anime_audio_preference: "",
		anime_audio_language: "",
		anime_subtitle_language: "",
		music_embed_lyrics: false,
		music_embed_artwork: false,
		media_server: "",
		use_hardlinks: false,
		import_extra_files: false,
		safety_template: "",
		validation_enabled: false,
		validation_mode: "",
		validation_failure_action: "",
		seed_then_cleanup: false,
	},
	profile_choices: {
		release_group_mode: [],
		regex_mode: [],
		anime_audio_preference: [],
		repack_policy: [],
		upgrade_replace_policy: [],
		search_sort_preference: [],
		season_pack_preference: [],
		validation_mode: [],
		validation_failure_action: [],
	},
	fallback_safety_template: "",
	music_quality: { tiers: [], groups: [], default_tiers: [] },
	naming_defaults: {
		movie_folder_format: "",
		movie_naming_format: "",
		show_folder_format: "",
		show_naming_format: "",
		anime_folder_format: "",
		anime_naming_format: "",
		music_artist_folder_format: "",
		music_album_folder_format: "",
		music_track_naming_format: "",
		music_multi_disc_format: "",
		illegal_char_replacement: "",
		colon_replacement: "",
	},
	naming_presets: {
		movie: [],
		show: [],
		anime: [],
		music: { artist: [], album: [], track: [], multiDisc: [] },
	},
	naming_tokens: { movie: [], show: [], anime: [], music: [] },
	default_indexers: { movie: [], show: [], anime: [], music: [] },
	extensions: {
		fixed_never_import: [],
		default_never_import: [],
		default_forbidden: [],
		default_allowed: { movie: [], show: [], anime: [], music: [] },
	},
};

// The choices of one setting, or the label of one value of it.
export function choicesFor(
	options: ProfileOptions,
	setting: ChoiceSetting,
): ProfileChoice[] {
	return options.profile_choices[setting] ?? [];
}

export function choiceFor(
	options: ProfileOptions,
	setting: ChoiceSetting,
	value: string,
): ProfileChoice | undefined {
	return choicesFor(options, setting).find(
		(choice) => choice.value === value,
	);
}

export const PROFILE_OPTIONS_QUERY_KEY = ["media-profiles", "options"];

// Options from the backend. They only change with a Kinora update, so they are fetched once.
export function useProfileOptions(): {
	options: ProfileOptions;
	loaded: boolean;
} {
	const { data } = useQuery({
		queryKey: PROFILE_OPTIONS_QUERY_KEY,
		queryFn: async () => {
			const response = await api.get("/media-profiles/options");
			return response.data as ProfileOptions;
		},
		staleTime: Infinity,
	});
	return { options: data ?? EMPTY_PROFILE_OPTIONS, loaded: Boolean(data) };
}
