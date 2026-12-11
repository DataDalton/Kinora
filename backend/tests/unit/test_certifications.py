"""Age ratings of every supported country map to the ages their rating bodies name, and items pick the rating that applies."""

import pytest

from app.services.certifications import RATING_AGES, certificationRank, itemAgeRating

REQUIRED_COUNTRIES = {
    "US",
    "GB",
    "DE",
    "FR",
    "CA",
    "AU",
    "NL",
    "NZ",
    "JP",
    "IE",
    "ES",
    "IT",
    "BR",
    "SE",
    "NO",
    "DK",
    "FI",
}

# Every rating each country uses, as TMDB and the rating bodies write it, with its age.
EXPECTED = {
    "US": {
        "G": 0,
        "PG": 10,
        "PG-13": 13,
        "R": 17,
        "NC-17": 18,
        "TV-Y": 0,
        "TV-Y7": 7,
        "TV-Y7-FV": 7,
        "TV-G": 0,
        "TV-PG": 10,
        "TV-14": 14,
        "TV-MA": 17,
    },
    "GB": {"U": 0, "UC": 0, "PG": 8, "12A": 12, "12": 12, "15": 15, "18": 18, "R18": 18},
    "DE": {"0": 0, "6": 6, "12": 12, "16": 16, "18": 18, "FSK 12": 12, "FSK16": 16, "FSK-18": 18},
    "FR": {"U": 0, "TP": 0, "10": 10, "12": 12, "16": 16, "18": 18, "-10": 10, "-12": 12, "-16": 16, "-18": 18},
    "CA": {
        "G": 0,
        "PG": 8,
        "14A": 14,
        "18A": 18,
        "R": 18,
        "A": 18,
        "C": 0,
        "C8": 8,
        "14+": 14,
        "18+": 18,
        "13+": 13,
        "16+": 16,
    },
    "AU": {
        "G": 0,
        "PG": 8,
        "M": 15,
        "MA15+": 15,
        "MA 15+": 15,
        "AV15+": 15,
        "R18+": 18,
        "X18+": 18,
        "RC": 18,
        "P": 0,
        "C": 0,
    },
    "NL": {"AL": 0, "6": 6, "9": 9, "12": 12, "14": 14, "16": 16, "18": 18},
    "NZ": {
        "G": 0,
        "PG": 8,
        "M": 16,
        "R13": 13,
        "R15": 15,
        "R16": 16,
        "R18": 18,
        "RP13": 13,
        "RP16": 16,
        "RP18": 18,
        "R": 18,
        "PGR": 10,
        "AO": 16,
    },
    "JP": {"G": 0, "PG12": 12, "PG-12": 12, "R15+": 15, "R-15": 15, "R18+": 18, "R-18": 18},
    "IE": {
        "G": 0,
        "PG": 8,
        "12A": 12,
        "12": 12,
        "15A": 15,
        "15": 15,
        "16": 16,
        "18": 18,
        "GA": 0,
        "Ch": 0,
        "YA": 13,
        "PS": 15,
        "MA": 18,
    },
    "ES": {
        "APTA": 0,
        "A": 0,
        "Ai": 0,
        "TP": 0,
        "7": 7,
        "7i": 7,
        "10": 10,
        "12": 12,
        "13": 13,
        "16": 16,
        "18": 18,
        "X": 18,
    },
    "IT": {"T": 0, "6+": 6, "14+": 14, "18+": 18, "VM14": 14, "VM18": 18},
    "BR": {"L": 0, "AL": 0, "Livre": 0, "10": 10, "12": 12, "14": 14, "16": 16, "18": 18},
    "SE": {"Btl": 0, "7": 7, "11": 11, "15": 15},
    "NO": {"A": 0, "6": 6, "9": 9, "12": 12, "15": 15, "18": 18},
    "DK": {"A": 0, "7": 7, "11": 11, "15": 15},
    "FI": {"S": 0, "K-7": 7, "K-12": 12, "K-16": 16, "K-18": 18, "K12": 12, "K16": 16, "7": 7, "KK": 18},
}


def test_every_required_country_has_a_rating_table():
    assert REQUIRED_COUNTRIES <= set(RATING_AGES)
    assert REQUIRED_COUNTRIES <= set(EXPECTED)


@pytest.mark.parametrize(
    "country, rating, age",
    [(country, rating, age) for country, ratings in EXPECTED.items() for rating, age in ratings.items()],
)
def test_each_rating_maps_to_its_age(country, rating, age):
    assert certificationRank(country, rating) == age


@pytest.mark.parametrize("country", sorted(REQUIRED_COUNTRIES))
def test_ratings_are_read_without_regard_to_case_or_spacing(country):
    for rating, age in EXPECTED[country].items():
        assert certificationRank(country.lower(), f" {rating.lower()} ") == age


@pytest.mark.parametrize(
    "country, rating",
    [
        ("US", "NR"),
        ("US", "Unrated"),
        ("US", "Not Rated"),
        ("GB", "E"),
        ("CA", "E"),
        ("DK", "F"),
        ("AU", "E"),
        ("SE", "Btl-X"),
        ("FI", "K-X"),
        ("US", ""),
        ("US", "   "),
        ("XX", "Family"),
        ("US", "99"),
    ],
)
def test_unknown_and_unrated_values_return_none(country, rating):
    assert certificationRank(country, rating) is None


def test_non_text_ratings_return_none():
    assert certificationRank("US", None) is None
    assert certificationRank("US", 13) is None


def test_a_bare_age_reads_as_that_age_in_any_country():
    assert certificationRank("XX", "12") == 12
    assert certificationRank("KR", "15+") == 15
    assert certificationRank("*", "18+") == 18
    assert certificationRank("", "7") == 7


def test_the_viewers_country_wins():
    certifications = {"US": "R", "GB": "15", "DE": "FSK 16"}
    assert itemAgeRating(certifications, "GB") == 15
    assert itemAgeRating(certifications, "de") == 16
    assert itemAgeRating(certifications, "US") == 17


def test_the_us_rating_applies_when_the_country_has_none():
    assert itemAgeRating({"US": "PG-13", "GB": "12A", "NL": "16"}, "FR") == 13


def test_the_lowest_known_age_applies_without_a_country_or_us_rating():
    assert itemAgeRating({"GB": "15", "NL": "12", "DE": "16"}, "FR") == 12


def test_unknown_ratings_are_skipped_when_picking():
    assert itemAgeRating({"FR": "NR", "US": "TV-14"}, "FR") == 14
    assert itemAgeRating({"FR": "???", "GB": "U"}, "FR") == 0
    assert itemAgeRating({"US": "NR"}, "US") is None


def test_an_adult_entry_stays_adult_in_every_country():
    assert itemAgeRating({"*": "18+"}, "GB") == 18
    assert itemAgeRating({"*": "18+", "US": "TV-14"}, "US") == 18
    assert itemAgeRating({"*": "18+", "JP": "R18+"}, "US") == 18


def test_missing_or_empty_certifications_return_none():
    assert itemAgeRating(None, "US") is None
    assert itemAgeRating({}, "US") is None
    assert itemAgeRating({"US": ""}, "US") is None
    assert itemAgeRating("PG", "US") is None
