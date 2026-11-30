"""Display rules for rows in the app_settings table, shared by every writer and the settings API."""

# Category for rows Kinora keeps for its own bookkeeping, such as the setup flag and the
# YTS crawl progress. The settings API leaves them out, so they never show as editable.
INTERNAL_CATEGORY = "internal"

# Words in a setting key whose display form is not the word with its first letter capitalized.
LABEL_WORDS = {
    "api": "API",
    "id": "ID",
    "opensubtitles": "OpenSubtitles",
    "rss": "RSS",
    "tmdb": "TMDB",
    "url": "URL",
    "yts": "YTS",
}


def settingLabel(key: str) -> str:
    """The display name for a setting key, such as "OpenSubtitles API Key" for opensubtitles_api_key."""
    return " ".join(LABEL_WORDS.get(word, word.capitalize()) for word in key.split("_") if word)
