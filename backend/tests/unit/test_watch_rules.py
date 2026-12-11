"""Smart collection rules. Every field and operator validates and compiles for every media type, literal
results fold away with their parameters, and seasonal windows, collection changes and certification
labels follow their rules."""

from datetime import date, datetime

import pytest

from app.services.watch import collections as watchCollections
from app.services.watch import rules
from app.services.watch.detail import certificationFor
from app.services.watch.rows import dayLabel

NOW = datetime(2026, 12, 1, 12, 0, 0)
CONTEXT = rules.RuleContext(now=NOW, profileId=7, region="GB")


def single(field, op, value, match="all"):
    return rules.validateRules({"match": match, "conditions": [{"field": field, "op": op, "value": value}]})


def compile(ruleSet, mediaType, alias="x"):
    params = []
    sql = rules.compileRules(ruleSet, mediaType, alias, params, CONTEXT)
    return sql, params


def placeholders(sql):
    import re

    return sorted({int(number) for number in re.findall(r"\$(\d+)", sql)})


def assertBound(sql, params):
    """Every parameter is referenced, numbered from 1 without gaps."""
    assert placeholders(sql) == list(range(1, len(params) + 1))


# Validation


@pytest.mark.parametrize(
    "condition",
    [
        {"field": "genre", "op": "includes", "value": "Action"},
        {"field": "genre", "op": "excludes", "value": ["Horror", "Drama"]},
        {"field": "keyword", "op": "includes", "value": ["christmas"]},
        {"field": "keyword", "op": "excludes", "value": "zombie"},
        {"field": "studio", "op": "includes", "value": "Pixar"},
        {"field": "studio", "op": "excludes", "value": ["A24"]},
        {"field": "director", "op": "includes", "value": "Greta Gerwig"},
        {"field": "director", "op": "excludes", "value": ["Someone"]},
        {"field": "decade", "op": "is", "value": 1990},
        {"field": "decade", "op": "isNot", "value": "1980s"},
        {"field": "year", "op": "is", "value": 2001},
        {"field": "year", "op": "isNot", "value": 2001},
        {"field": "year", "op": "gte", "value": 2000},
        {"field": "year", "op": "lte", "value": 1999},
        {"field": "year", "op": "between", "value": [1990, 1999]},
        {"field": "resolution", "op": "is", "value": "2160p"},
        {"field": "resolution", "op": "gte", "value": "1080p"},
        {"field": "resolution", "op": "lte", "value": "720p"},
        {"field": "hdr", "op": "is", "value": True},
        {"field": "hdr", "op": "is", "value": False},
        {"field": "addedWithinDays", "op": "within", "value": 30},
        {"field": "addedWithinDays", "op": "lte", "value": 7},
        {"field": "mediaType", "op": "is", "value": "movie"},
        {"field": "mediaType", "op": "isNot", "value": ["show", "anime"]},
        {"field": "certificationMaxAge", "op": "lte", "value": 12},
        {"field": "unwatchedInStartedSeries", "op": "is", "value": True},
        {"field": "unwatchedInStartedSeries", "op": "is", "value": False},
        {"field": "tmdbCollection", "op": "is", "value": 10},
    ],
)
def test_every_field_and_operator_validates(condition):
    validated = rules.validateRules({"match": "all", "conditions": [condition]})
    assert validated["conditions"][0]["field"] == condition["field"]
    assert validated["conditions"][0]["op"] in rules.FIELD_OPS[condition["field"]]


def test_validation_normalizes_values():
    validated = rules.validateRules(
        {
            "conditions": [
                {"field": "genre", "op": "includes", "value": " Action "},
                {"field": "keyword", "op": "includes", "value": ["Heist", "heist", "Crew"]},
                {"field": "decade", "op": "is", "value": "1990s"},
                {"field": "mediaType", "op": "is", "value": ["movie", "movie"]},
                {"field": "addedWithinDays", "op": "lte", "value": 7},
            ]
        }
    )
    assert validated["match"] == "all"
    values = [condition["value"] for condition in validated["conditions"]]
    assert values == [["Action"], ["Heist", "Crew"], 1990, ["movie"], 7]
    assert validated["conditions"][4]["op"] == "within"


@pytest.mark.parametrize(
    "raw",
    [
        None,
        [],
        {"match": "some", "conditions": [{"field": "genre", "op": "includes", "value": "x"}]},
        {"conditions": []},
        {"conditions": "genre"},
        {"conditions": [{"field": "colour", "op": "is", "value": "red"}]},
        {"conditions": [{"field": "genre", "op": "is", "value": "Action"}]},
        {"conditions": [{"field": "genre", "op": "includes", "value": ""}]},
        {"conditions": [{"field": "genre", "op": "includes", "value": [1]}]},
        {"conditions": [{"field": "genre", "op": "includes", "value": [f"g{n}" for n in range(21)]}]},
        {"conditions": [{"field": "decade", "op": "is", "value": 1995}]},
        {"conditions": [{"field": "decade", "op": "is", "value": "nineties"}]},
        {"conditions": [{"field": "year", "op": "is", "value": 1500}]},
        {"conditions": [{"field": "year", "op": "is", "value": True}]},
        {"conditions": [{"field": "year", "op": "is", "value": 2000.5}]},
        {"conditions": [{"field": "year", "op": "between", "value": [2000]}]},
        {"conditions": [{"field": "year", "op": "between", "value": [2010, 2000]}]},
        {"conditions": [{"field": "resolution", "op": "is", "value": "8k"}]},
        {"conditions": [{"field": "hdr", "op": "is", "value": "yes"}]},
        {"conditions": [{"field": "addedWithinDays", "op": "within", "value": 0}]},
        {"conditions": [{"field": "mediaType", "op": "is", "value": "episode"}]},
        {"conditions": [{"field": "mediaType", "op": "is", "value": []}]},
        {"conditions": [{"field": "certificationMaxAge", "op": "lte", "value": 40}]},
        {"conditions": [{"field": "unwatchedInStartedSeries", "op": "is", "value": 1}]},
        {"conditions": [{"field": "tmdbCollection", "op": "is", "value": 0}]},
        {"conditions": [{"field": "genre", "op": "includes", "value": "x"}] * 21},
        {"conditions": ["genre"]},
    ],
)
def test_unusable_rules_are_refused_with_a_reason(raw):
    with pytest.raises(rules.RuleError) as raised:
        rules.validateRules(raw)
    assert str(raised.value)


# Compiling each field


@pytest.mark.parametrize("field", ["genre", "keyword", "studio", "director"])
@pytest.mark.parametrize("mediaType", rules.DETAIL_TYPES)
def test_list_fields_match_lower_case_names_or_never(field, mediaType):
    sql, params = compile(single(field, "includes", ["Action", "Heist"]), mediaType)
    column = rules.LIST_COLUMNS[field].get(mediaType)
    if column:
        assert sql == f"name_keys(x.{column}) && $1::text[]"
        assert params == [["action", "heist"]]
    elif field == "studio" and mediaType == "album":
        assert sql == "lower(x.label) = ANY($1::text[])"
        assert params == [["action", "heist"]]
    else:
        assert sql == "FALSE" and params == []
    assertBound(sql, params)


@pytest.mark.parametrize("field", ["genre", "keyword", "studio", "director"])
@pytest.mark.parametrize("mediaType", rules.DETAIL_TYPES)
def test_excludes_negates_the_list_match(field, mediaType):
    sql, params = compile(single(field, "excludes", "Action"), mediaType)
    included, _ = compile(single(field, "includes", "Action"), mediaType)
    if included == "FALSE":
        assert sql == "TRUE" and params == []
    else:
        assert sql == f"NOT ({included})"
    assertBound(sql, params)


@pytest.mark.parametrize(
    "mediaType,column",
    [("movie", "release_date"), ("show", "first_air_date"), ("anime", "season_year"), ("album", "release_date")],
)
def test_decade_compares_the_year_of_each_type(mediaType, column):
    sql, params = compile(single("decade", "is", 1990), mediaType)
    assert column in sql and params == [1990, 2000]
    assert ">= $1::int" in sql and "< $2::int" in sql
    negated, negatedParams = compile(single("decade", "isNot", 1990), mediaType)
    assert negated == f"NOT ({sql})" and negatedParams == params


@pytest.mark.parametrize(
    "op,value,comparison,expected",
    [
        ("is", 2001, "= $1::int", [2001]),
        ("gte", 2000, ">= $1::int", [2000]),
        ("lte", 1999, "<= $1::int", [1999]),
        ("between", [1990, 1999], "BETWEEN $1::int AND $2::int", [1990, 1999]),
    ],
)
@pytest.mark.parametrize("mediaType", rules.DETAIL_TYPES)
def test_year_operators(op, value, comparison, expected, mediaType):
    sql, params = compile(single("year", op, value), mediaType)
    assert comparison in sql and params == expected
    assert rules.yearSql(mediaType, "x") in sql


def test_year_is_not_negates_equality():
    sql, params = compile(single("year", "isNot", 2001), "movie")
    assert sql.startswith("NOT (COALESCE(") and "= $1::int" in sql and params == [2001]


@pytest.mark.parametrize("op,comparison", [("is", "="), ("gte", ">="), ("lte", "<=")])
@pytest.mark.parametrize("mediaType", rules.DETAIL_TYPES)
def test_resolution_reads_the_files_of_video_types(op, comparison, mediaType):
    sql, params = compile(single("resolution", op, "1080p"), mediaType)
    if mediaType == "album":
        assert sql == "FALSE" and params == []
        return
    assert f"media_type = '{mediaType}'" in sql and f"END) {comparison} $1::int" in sql
    assert params == [1080]


@pytest.mark.parametrize("value", [True, False])
@pytest.mark.parametrize("mediaType", rules.DETAIL_TYPES)
def test_hdr_matches_video_types_only(value, mediaType):
    sql, params = compile(single("hdr", "is", value), mediaType)
    if mediaType == "album":
        assert sql == "FALSE"
    else:
        # A file probed as SDR carries hdr_type SDR, which is not HDR.
        assert "COALESCE(x_file.hdr_type, 'SDR') <> 'SDR'" in sql
        assert sql.startswith("NOT ") is (value is False)
    assert params == []


@pytest.mark.parametrize("mediaType", rules.DETAIL_TYPES)
def test_added_within_days_compares_with_the_context_clock(mediaType):
    sql, params = compile(single("addedWithinDays", "within", 10), mediaType)
    assert sql == "x.added_at >= $1::timestamp"
    assert params == [datetime(2026, 11, 21, 12, 0, 0)]


@pytest.mark.parametrize("mediaType", rules.DETAIL_TYPES)
def test_media_type_folds_to_a_literal(mediaType):
    sql, params = compile(single("mediaType", "is", ["movie", "album"]), mediaType)
    assert sql == ("TRUE" if mediaType in ("movie", "album") else "FALSE") and params == []
    negated, _ = compile(single("mediaType", "isNot", ["movie", "album"]), mediaType)
    assert negated == ("FALSE" if mediaType in ("movie", "album") else "TRUE")


@pytest.mark.parametrize("mediaType", ["movie", "show", "anime"])
def test_certification_max_age_reads_the_stored_age_rating(mediaType):
    sql, params = compile(single("certificationMaxAge", "lte", 12), mediaType)
    assert sql == "COALESCE(x.age_rating <= $1::int, FALSE)"
    assert params == [12]
    assertBound(sql, params)


def test_certification_max_age_for_albums_hides_explicit_below_adult_age():
    assert compile(single("certificationMaxAge", "lte", 12), "album")[0].startswith("NOT (COALESCE(x.explicit")
    assert compile(single("certificationMaxAge", "lte", 18), "album") == ("TRUE", [])


@pytest.mark.parametrize("mediaType", rules.DETAIL_TYPES)
def test_unwatched_in_started_series_needs_a_series_and_a_profile(mediaType):
    sql, params = compile(single("unwatchedInStartedSeries", "is", True), mediaType)
    if mediaType in ("show", "anime"):
        table = "episodes" if mediaType == "show" else "anime_episodes"
        assert f"FROM {table}" in sql and params == [7]
        negated, _ = compile(single("unwatchedInStartedSeries", "is", False), mediaType)
        assert negated == f"NOT ({sql})"
    else:
        assert sql == "FALSE" and params == []
    withoutProfile = rules.compileRules(
        single("unwatchedInStartedSeries", "is", True), mediaType, "x", [], rules.RuleContext(now=NOW)
    )
    assert withoutProfile == "FALSE"


@pytest.mark.parametrize("mediaType", rules.DETAIL_TYPES)
def test_tmdb_collection_matches_movies_only(mediaType):
    sql, params = compile(single("tmdbCollection", "is", 10), mediaType)
    if mediaType == "movie":
        assert sql == "x.collection_id = $1::int" and params == [10]
    else:
        assert sql == "FALSE" and params == []


# Combining


def test_all_joins_with_and_and_any_with_or():
    conditions = [
        {"field": "genre", "op": "includes", "value": "Action"},
        {"field": "year", "op": "gte", "value": 2000},
    ]
    both, params = compile(rules.validateRules({"match": "all", "conditions": conditions}), "movie")
    either, _ = compile(rules.validateRules({"match": "any", "conditions": conditions}), "movie")
    assert ") AND (" in both and ") OR (" in either
    assert params == [["action"], 2000]
    assertBound(both, params)


def test_a_false_condition_folds_all_and_drops_its_parameters():
    ruleSet = rules.validateRules(
        {
            "match": "all",
            "conditions": [
                {"field": "genre", "op": "includes", "value": "Action"},
                {"field": "tmdbCollection", "op": "is", "value": 10},
            ],
        }
    )
    assert compile(ruleSet, "show") == ("FALSE", [])
    sql, params = compile(ruleSet, "movie")
    assert params == [["action"], 10]
    assertBound(sql, params)


def test_any_keeps_matching_parts_and_renumbers_around_dropped_ones():
    ruleSet = rules.validateRules(
        {
            "match": "any",
            "conditions": [
                {"field": "tmdbCollection", "op": "is", "value": 10},
                {"field": "keyword", "op": "includes", "value": "christmas"},
            ],
        }
    )
    sql, params = compile(ruleSet, "show")
    assert params == [["christmas"]]
    assertBound(sql, params)
    assert compile(rules.validateRules({"match": "any", "conditions": [ruleSet["conditions"][0]]}), "show") == (
        "FALSE",
        [],
    )


def test_a_true_condition_folds_any():
    ruleSet = rules.validateRules(
        {
            "match": "any",
            "conditions": [
                {"field": "genre", "op": "includes", "value": "Action"},
                {"field": "mediaType", "op": "is", "value": "show"},
            ],
        }
    )
    assert compile(ruleSet, "show") == ("TRUE", [])


def test_parameters_continue_after_the_ones_already_bound():
    params = ["earlier"]
    sql = rules.compileRules(single("year", "is", 2001), "movie", "x", params, CONTEXT)
    assert "$2::int" in sql and params == ["earlier", 2001]


def test_rule_media_types_and_profile_use():
    assert rules.ruleMediaTypes(single("tmdbCollection", "is", 3)) == ["movie"]
    assert rules.ruleMediaTypes(single("resolution", "is", "2160p")) == ["movie", "show", "anime"]
    assert rules.ruleMediaTypes(single("genre", "includes", "Rock")) == list(rules.DETAIL_TYPES)
    assert rules.ruleMediaTypes(single("mediaType", "is", "album")) == ["album"]
    assert rules.usesProfile(single("unwatchedInStartedSeries", "is", True))
    assert not rules.usesProfile(single("genre", "includes", "Rock"))


def test_resolution_tier_reads_sizes_and_labels():
    tier = rules.resolutionTierSql("value")
    assert "3200" in tier and "'2160|4k|uhd'" in tier and "1080" in tier


# Collections and labels


@pytest.mark.parametrize(
    "start,end,today,inside",
    [
        ("12-01", "12-31", date(2026, 12, 1), True),
        ("12-01", "12-31", date(2026, 12, 31), True),
        ("12-01", "12-31", date(2026, 11, 30), False),
        ("12-01", "12-31", date(2027, 1, 1), False),
        ("12-15", "01-05", date(2026, 12, 20), True),
        ("12-15", "01-05", date(2027, 1, 5), True),
        ("12-15", "01-05", date(2027, 1, 6), False),
        ("10-01", "10-31", date(2026, 10, 15), True),
    ],
)
def test_seasonal_windows(start, end, today, inside):
    collection = {"kind": "seasonal", "seasonal_start": start, "seasonal_end": end}
    assert watchCollections.inSeason(collection, today) is inside


def test_other_kinds_are_always_in_season():
    assert watchCollections.inSeason({"kind": "smart"}, date(2026, 6, 1))


@pytest.mark.parametrize("value", ["13-01", "12-32", "1201", "12-1", None, "aa-bb"])
def test_seasonal_days_are_checked(value):
    with pytest.raises(watchCollections.CollectionError):
        watchCollections.parseDay(value)


def test_collection_changes_check_kinds_rules_and_windows():
    manual = watchCollections.normalizeChange({"name": " Picks "})
    assert manual["name"] == "Picks" and manual["kind"] == "manual" and manual["rules"] is None
    smart = watchCollections.normalizeChange(
        {
            "name": "Action",
            "kind": "smart",
            "rules": {"conditions": [{"field": "genre", "op": "includes", "value": "Action"}]},
        }
    )
    assert smart["rules"]["conditions"][0]["value"] == ["Action"]
    seasonal = watchCollections.normalizeChange(
        {
            "name": "Winter",
            "kind": "seasonal",
            "seasonalStart": "12-15",
            "seasonalEnd": "01-05",
            "rules": {"conditions": [{"field": "keyword", "op": "includes", "value": "snow"}]},
        }
    )
    assert (seasonal["seasonal_start"], seasonal["seasonal_end"]) == ("12-15", "01-05")
    for values in (
        {"name": "", "kind": "manual"},
        {"name": "No rules", "kind": "smart"},
        {"name": "Rules on manual", "kind": "manual", "rules": {"conditions": []}},
        {
            "name": "No window",
            "kind": "seasonal",
            "rules": {"conditions": [{"field": "year", "op": "is", "value": 2000}]},
        },
        {"name": "Bad kind", "kind": "other"},
        {
            "name": "Items on smart",
            "kind": "smart",
            "items": [{"mediaType": "movie", "id": 1}],
            "rules": smart["rules"],
        },
        {"name": "Bad sort", "sort": "colour"},
    ):
        with pytest.raises(watchCollections.CollectionError):
            watchCollections.normalizeChange(values)


def test_an_update_keeps_what_it_does_not_name():
    existing = {
        "name": "Old",
        "kind": "smart",
        "rules": {"match": "all", "conditions": [{"field": "year", "op": "is", "value": 2000}]},
    }
    columns = watchCollections.normalizeChange({"description": "New words"}, existing)
    assert "name" not in columns and columns["description"] == "New words" and columns["kind"] == "smart"


def test_certification_label_for_the_region():
    assert certificationFor({"US": "PG-13", "GB": "12A"}, "GB") == "12A"
    assert certificationFor({"US": "PG-13", "DE": "12"}, "GB") == "PG-13"
    assert certificationFor({"*": "18+"}, "GB") == "18+"
    assert certificationFor({"DE": "16", "FR": "12"}, "GB") == "12"
    assert certificationFor({}, "US") is None
    assert certificationFor(None, "US") is None


def test_coming_day_labels():
    today = date(2026, 12, 1)
    assert dayLabel(today, today) == "Today"
    assert dayLabel(date(2026, 12, 2), today) == "Tomorrow"
    assert dayLabel(date(2026, 12, 4), today) == "Friday"
