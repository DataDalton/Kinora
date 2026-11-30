import ISO6391 from "iso-639-1";
import { MediaProfileFormData } from "./types";
import { EMPTY_PROFILE_OPTIONS, ProfileOptions } from "./profileOptions";

// Every ISO 639-1 language. The backend reads each of them from release names.
export const LANGUAGES = ISO6391.getAllCodes().map((code) => ({
	code,
	name: ISO6391.getName(code),
	nativeName: ISO6391.getNativeName(code),
}));

// Default form data factory function
export const createDefaultFormData = (
	defaultLanguage: string = "en",
	options: ProfileOptions = EMPTY_PROFILE_OPTIONS,
): MediaProfileFormData => ({
	name: "",
	// Per-media-type quality: Movies
	movie_resolutions: [...options.default_resolutions],
	movie_codecs: [],
	movie_sources: [],
	movie_audio_codecs: [],
	movie_audio_channels: [],
	movie_hdr_formats: [],
	movie_editions: [],
	movie_min_size: null,
	movie_max_size: null,
	// Per-media-type quality: TV Shows
	show_resolutions: [...options.default_resolutions],
	show_codecs: [],
	show_sources: [],
	show_audio_codecs: [],
	show_audio_channels: [],
	show_hdr_formats: [],
	show_min_size: null,
	show_max_size: null,
	// Per-media-type quality: Anime
	anime_resolutions: [...options.default_resolutions],
	anime_codecs: [],
	anime_sources: [],
	anime_audio_codecs: [],
	anime_audio_channels: [],
	anime_hdr_formats: [],
	anime_min_size: null,
	anime_max_size: null,
	// Common settings
	languages: [defaultLanguage],
	subtitle_languages: [],
	// Single value settings
	...options.profile_defaults,
	// Indexers per media type
	movie_indexers: [...options.default_indexers.movie],
	show_indexers: [...options.default_indexers.show],
	anime_indexers: [...options.default_indexers.anime],
	music_indexers: [...options.default_indexers.music],
	// Search filters typed in the editor
	release_group_filter: "",
	custom_regex: "",
	// File output settings
	never_import_extensions: [...options.extensions.default_never_import],
	// Naming formats
	...options.naming_defaults,
	// Music settings
	music_quality_tiers: [...options.music_quality.default_tiers],
	// Torrent validation settings
	forbidden_extensions: [...options.extensions.default_forbidden],
	movie_allowed_extensions: [...options.extensions.default_allowed.movie],
	show_allowed_extensions: [...options.extensions.default_allowed.show],
	anime_allowed_extensions: [...options.extensions.default_allowed.anime],
	music_allowed_extensions: [...options.extensions.default_allowed.music],
	// Seeding overrides (null = inherit global default)
	seed_ratio_limit: null,
	seed_time_limit: null,
	inactive_seed_time_limit: null,
	auto_recovery: null,
});
