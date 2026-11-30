"""Global release facts in the convergence tiebreak, with no database."""

from app.services.mesh import convergence, globaluse


class FakeRelease:
    def __init__(self, infoHash, raw=None):
        self.info_hash = infoHash
        self.raw_data = raw or {}
        self.title = "t"
        self.seeders = 1


def sortByScoreThenRank(scored):
    return sorted(scored, key=lambda pair: (pair[0], *convergence.rankKey(pair[1])), reverse=True)


def test_facts_from_enough_keys_add_to_the_tiebreak():
    backed, plain = FakeRelease("a" * 40), FakeRelease("b" * 40)
    convergence.annotateGlobalFacts([backed, plain], {"a" * 40: 3})
    assert convergence.rankKey(backed) == (globaluse.FACT_RANK_CAP, 0, 0)
    assert convergence.rankKey(plain) == (0, 0, 0)
    assert convergence.tiebreak(plain) == (0, 0), "a release without facts keeps the member tiebreak"


def test_facts_count_no_more_than_the_cap():
    confirmed = FakeRelease("c" * 40, {"mesh_rank": [2, 0]})
    convergence.annotateGlobalFacts([confirmed], {"c" * 40: 5})
    assert convergence.rankKey(confirmed)[0] == 2 + globaluse.FACT_RANK_CAP


def test_facts_that_no_longer_agree_are_taken_off():
    release = FakeRelease("a" * 40)
    convergence.annotateGlobalFacts([release], {"a" * 40: 3})
    convergence.annotateGlobalFacts([release], {})
    assert convergence.rankKey(release) == (0, 0, 0)


def test_a_forged_raw_value_counts_for_nothing():
    assert convergence.globalFacts(FakeRelease("d" * 40, {"mesh_global_facts": 50})) == 0


def test_facts_never_lift_a_release_over_a_better_score():
    lower, higher = FakeRelease("e" * 40), FakeRelease("f" * 40)
    convergence.annotateGlobalFacts([lower], {"e" * 40: 4})
    ranked = sortByScoreThenRank([(10, lower), (11, higher)])
    assert ranked[0][0] == 11


def test_fact_weights():
    assert (globaluse.FACT_MIN_KEYS, globaluse.FACT_MIN_TOTAL, globaluse.FACT_MIN_WEIGHT) == (3, 2.0, 0.5)
