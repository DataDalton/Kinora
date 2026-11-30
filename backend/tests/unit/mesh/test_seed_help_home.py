"""The seed help stop condition comes from verify, and its state labels are served with each row."""

from app.services.mesh import seedhelp, verify


def test_stop_condition_and_version_come_from_verify():
    assert seedhelp.STOP_CONDITION is verify.STOP_CONDITION
    assert seedhelp.STOP_CONDITION_MIN_WEBAPI is verify.STOP_CONDITION_MIN_WEBAPI
    assert not hasattr(seedhelp, "MIN_WEBAPI")


def test_each_row_carries_its_state_label():
    for state, label in seedhelp.STATE_LABELS.items():
        row = seedhelp._viewRow({"state": state, "detail": "Recheck found missing pieces"})
        assert row["state_label"] == label
        assert row["detail"] == "Recheck found missing pieces"


def test_a_detail_repeating_the_label_is_dropped():
    label = seedhelp.STATE_LABELS["seeding"]
    row = seedhelp._viewRow({"state": "seeding", "detail": label})
    assert row["state_label"] == label
    assert row["detail"] is None
