"""Built-in indexer names and the public tracker list, shared by magnets, profiles and the mesh."""

from app.services.indexers.names import BUILTIN_INDEXERS
from app.services.trackers import PUBLIC_TRACKERS


def test_builtin_indexers():
    assert BUILTIN_INDEXERS == ("YTS", "1337x", "Nyaa", "ext.to")


def test_profile_default_indexers_are_builtin():
    from app.api.v1.endpoints.media_profiles import DEFAULT_PROFILE_INDEXERS

    assert set(DEFAULT_PROFILE_INDEXERS) == {"movie", "show", "anime", "music"}
    for mediaType, names in DEFAULT_PROFILE_INDEXERS.items():
        assert set(names) <= set(BUILTIN_INDEXERS), mediaType


def test_public_trackers_are_announce_urls():
    assert PUBLIC_TRACKERS
    assert len(set(PUBLIC_TRACKERS)) == len(PUBLIC_TRACKERS)
    for url in PUBLIC_TRACKERS:
        assert url.startswith(("udp://", "http://", "https://")), url
        assert url.endswith("/announce"), url
