"""Profile safety templates and trust tiers in release_trust, with sites, uploader categories and copy merging."""

import pytest

from app.services import release_trust as trust
from app.services.indexers.base import TorrentRelease

TRUSTED_LIST = [{"display_name": "Good", "ext_name": "GoodExt", "leetx_name": "Good1337"}]


@pytest.fixture(autouse=True)
def customSites(monkeypatch):
    """Every test starts with no user-defined indexers and never loads them from the database."""
    monkeypatch.setattr(trust, "_customSites", {})

    async def noRegistry():
        return None

    monkeypatch.setattr(trust, "_loadCustomSites", noRegistry)


def release(**fields):
    fields.setdefault("title", "Movie.2020.1080p.WEB-DL.x264-GRP")
    return TorrentRelease(**fields)


@pytest.mark.parametrize(
    "label, key",
    [
        ("thepiratebay.org", "tpb"),
        ("EZTVx.to", "eztv"),
        ("1337x.to", "1337x"),
        ("YTS.mx", "yts"),
        ("ext.to", "ext"),
        ("YggTorrent", "yggtorrent"),
        ("unknown site", None),
        ("", None),
        (None, None),
    ],
)
def test_canonical_site(label, key):
    assert trust.canonicalSite(label) == key


def test_source_tiers():
    for site in ("1337x", "yts", "nyaa"):
        assert trust.sourceTier(site) == "balanced", site
    for site in ("tpb", "dht", "uindex", "ext", "eztv"):
        assert trust.sourceTier(site) == "open", site
    assert trust.sourceTier("nowhere") == "open"
    assert trust.sourceTier(None) == "open"


def test_custom_site_tiers():
    trust.setCustomSites({"custom:1": ("Mine", "trusted", True), "custom:2": ("Other", "balanced", True)})
    assert trust.sourceTier("custom:1") == "balanced"
    assert trust.sourceTier("custom:2") == "balanced"
    assert trust.sourceTier("custom:3") == "open"
    assert trust.isCustomSite("custom:1")
    assert not trust.isCustomSite("tpb")


def test_category_from_the_kinora_list():
    leetx = release(indexer="1337x", uploader="good1337")
    assert trust.categoryFor(leetx, TRUSTED_LIST) == "kinora_list"
    extNoBadge = release(indexer="ext.to", uploader="GoodExt")
    assert trust.categoryFor(extNoBadge, TRUSTED_LIST) is None
    extBadge = release(indexer="ext.to", uploader="GoodExt", uploader_badge="ext_verified")
    assert trust.categoryFor(extBadge, TRUSTED_LIST) == "kinora_list"
    extFrom1337 = release(indexer="ext.to", uploader="Good1337", origin_sites=["1337x"])
    assert trust.categoryFor(extFrom1337, TRUSTED_LIST) == "kinora_list"
    copiedName = release(indexer="ext.to", uploader="Good1337", origin_sites=["tpb"])
    assert trust.categoryFor(copiedName, TRUSTED_LIST) is None


def test_category_from_badges_and_trusted_indexers():
    assert trust.categoryFor(release(uploader_badge="ext_verified"), []) == "ext_verified"
    assert trust.categoryFor(release(uploader_badge="nyaa_trusted"), []) == "nyaa_trusted"
    assert trust.categoryFor(release(uploader_badge="nyaa_remake"), []) is None
    trust.setCustomSites({"custom:1": ("Mine", "trusted", True)})
    assert trust.categoryFor(release(origin_sites=["custom:1"]), []) == "indexer_trusted"


@pytest.mark.parametrize(
    "template, category, sites, allowed",
    [
        ("open", None, ["tpb"], True),
        ("trusted", "nyaa_trusted", ["tpb"], True),
        ("trusted", None, ["1337x"], False),
        ("balanced", None, ["1337x"], True),
        ("balanced", None, ["tpb", "dht"], False),
        ("balanced", "ext_verified", ["tpb"], True),
        ("unknown", None, [], True),
        (None, None, [], True),
    ],
)
def test_templates(template, category, sites, allowed):
    ok, reason = trust.isAllowed(release(trust_category=category, origin_sites=sites), template)
    assert ok is allowed
    assert (reason is None) is allowed


def test_inactive_custom_indexer_is_refused_in_every_template():
    trust.setCustomSites({"custom:1": ("Mine", "trusted", False)})
    ok, reason = trust.isAllowed(release(origin_sites=["custom:1"]), "open")
    assert not ok
    assert "turned off" in reason
    ok, _ = trust.isAllowed(release(origin_sites=["custom:9"]), "open")
    assert not ok


def test_site_check_could_allow():
    rel = release(indexer="ext.to", detail_url="https://ext.to/x")
    assert trust.siteCheckCouldAllow(rel, "balanced")
    assert not trust.siteCheckCouldAllow(rel, "trusted")
    assert not trust.siteCheckCouldAllow(release(indexer="1337x", detail_url="u"), "balanced")
    assert not trust.siteCheckCouldAllow(
        release(indexer="ext.to", detail_url="u", trust_category="ext_verified"), "balanced"
    )


async def test_annotate_merges_copies_and_keeps_the_best_trust():
    direct = release(indexer="1337x", info_hash="AB" * 20, seeders=5, origin_sites=["1337x"], magnet="magnet:?x")
    viaExt = release(
        indexer="ext.to", info_hash="ab" * 20, seeders=50, origin_sites=["tpb"], uploader_badge="ext_verified"
    )
    other = release(title="Other.2020.1080p", indexer="ext.to", seeders=1, origin_sites=["dht"])
    merged = await trust.annotate([direct, viaExt, other], TRUSTED_LIST)
    assert len(merged) == 2
    kept = merged[0]
    assert kept is direct
    assert kept.origin_sites == ["1337x", "tpb"]
    assert kept.trust_category == "ext_verified"
    assert kept.uploader_badge == "ext_verified"
    assert merged[1].trust_category is None


async def test_annotate_matches_titles_by_size_when_hashes_are_missing():
    a = release(title="Movie 2020 1080p", size=1000, origin_sites=["1337x"])
    b = release(title="Movie.2020.1080p", size=1005, origin_sites=["tpb"])
    c = release(title="Movie.2020.1080p", size=2000, origin_sites=["dht"])
    merged = await trust.annotate([a, b, c], [])
    assert len(merged) == 2
    assert merged[0].origin_sites == ["1337x", "tpb"]


async def test_annotate_keeps_custom_indexer_copies_apart():
    trust.setCustomSites({"custom:1": ("Mine", "trusted", True)})
    mine = release(info_hash="cd" * 20, origin_sites=["custom:1"])
    public = release(info_hash="cd" * 20, origin_sites=["tpb"])
    merged = await trust.annotate([mine, public], [])
    assert len(merged) == 2
    assert merged[0].trust_category == "indexer_trusted"
    assert merged[1].trust_category is None


def test_describe_template():
    trust.setCustomSites({"custom:1": ("mine", "trusted", True)})
    described = trust.describeTemplate("balanced")
    assert described["template"] == "balanced"
    keys = [source["key"] for source in described["sources"]]
    assert keys[: len(trust.SITES)] == list(trust.SITES)
    custom = described["sources"][-1]
    assert custom == {"key": "custom:1", "name": "mine", "tier": "balanced", "custom": True, "custom_tier": "trusted"}
    categories = {c["key"]: c["trusted"] for c in described["uploader_categories"]}
    assert categories == {
        "kinora_list": True,
        "ext_verified": True,
        "nyaa_trusted": True,
        "indexer_trusted": True,
        None: False,
    }


def test_new_profiles_default_to_trusted():
    assert trust.DEFAULT_TEMPLATE_FOR_NEW_PROFILES == "trusted"
    assert trust.TEMPLATES == ("trusted", "balanced", "open")
