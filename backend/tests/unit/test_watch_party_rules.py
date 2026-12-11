"""Invite links, guest tokens, the shared playback state, names, message budgets, guest session limits and the ending rules of watch parties."""

from datetime import datetime, timezone

from app.services.playback import quality, records
from app.services.watch_party import activity, guest_playback, messages, parties, state, tokens


def test_invite_tokens_name_the_party_and_stop_working_with_a_new_nonce():
    nonce = tokens.newNonce()
    invite = tokens.inviteToken(42, nonce)
    partyId, mac = tokens.parseInvite(invite)
    assert partyId == 42
    assert tokens.inviteMatches(42, nonce, mac)
    assert not tokens.inviteMatches(43, nonce, mac), "a mac is bound to its party"
    assert not tokens.inviteMatches(42, tokens.newNonce(), mac), "a new nonce ends the old link"
    for bad in (None, "", "42", "42.short", f"x.{mac}", f"42.{mac}!", f"42.{mac}A"):
        assert tokens.parseInvite(bad) is None


def test_an_invite_naming_an_id_past_the_integer_column_is_malformed():
    largest = tokens.MAX_PARTY_ID
    assert tokens.parseInvite(tokens.inviteToken(largest, tokens.newNonce()))[0] == largest
    assert tokens.parseInvite(tokens.inviteToken(largest + 1, tokens.newNonce())) is None
    assert tokens.parseInvite(tokens.inviteToken(9999999999, tokens.newNonce())) is None


def test_guest_tokens_are_random_and_only_their_hash_is_kept():
    first, second = tokens.newGuestToken(), tokens.newGuestToken()
    assert first != second
    assert tokens.hashGuestToken(first) != first and len(tokens.hashGuestToken(first)) == 64
    assert tokens.hashGuestToken(first) == tokens.hashGuestToken(first)
    for bad in (None, "", "short", "a" * 100, "not a token with spaces in it at all, really"):
        assert tokens.hashGuestToken(bad) is None


def test_the_expected_position_moves_with_the_server_clock_only_while_playing():
    playing = {"paused": False, "position": 10.0, "rate": 1.5, "at": 1000.0}
    assert state.expectedPosition(playing, 1000.0) == 10.0
    assert state.expectedPosition(playing, 1004.0) == 16.0
    assert state.expectedPosition({**playing, "paused": True}, 1004.0) == 10.0
    assert state.expectedPosition(playing, 990.0) == 10.0, "a clock behind the stamp never moves back"


def test_names_and_chat_drop_control_characters():
    assert parties.cleanName("  Sam\u0000  the\tgreat ") == "Sam the great"
    assert parties.cleanName("\u0007 ") is None
    assert len(parties.cleanName("x" * 100)) == parties.MAX_NAME_LENGTH
    assert parties.cleanChat(" hi\u0007\nthere ") == "hi\nthere"
    assert parties.cleanChat(None) is None


def test_a_party_is_active_until_it_ends():
    assert parties.isActive({"ended_at": None})
    assert not parties.isActive({"ended_at": datetime(2026, 12, 6, 20, 0, tzinfo=timezone.utc)})
    assert not parties.isActive(None)
    assert parties.endedReason({"end_reason": parties.END_IDLE}) == parties.END_MESSAGES[parties.END_IDLE]
    assert parties.endedReason({"end_reason": None}) == "This watch party ended."


def test_the_ending_rules_follow_activity_presence_and_the_host():
    now = 1_000_000.0
    fresh = {name: now for name in activity.COUNTED_FIELDS}
    stays = {"end_when_host_leaves": False}
    leaves = {"end_when_host_leaves": True}
    assert activity.endReasonFor(stays, fresh, now) is None
    # A finished last item ends the party once its countdown runs out, not before.
    finishing = {**fresh, activity.FIELD_FINISHING: now + 1}
    assert activity.endReasonFor(stays, finishing, now) is None
    assert activity.endReasonFor(stays, finishing, now + 1) == parties.END_FINISHED
    # The host leaving ends only a party set to end then, after the grace period.
    hostGone = {**fresh, activity.FIELD_HOST: now - activity.HOST_GONE_SECONDS}
    assert activity.endReasonFor(leaves, hostGone, now) == parties.END_HOST_LEFT
    assert activity.endReasonFor(leaves, {**hostGone, activity.FIELD_HOST: now - 1}, now) is None
    assert activity.endReasonFor(stays, hostGone, now) is None
    # Nobody there for the empty period ends any party, guests count as someone.
    empty = {**fresh, activity.FIELD_PRESENT: now - activity.EMPTY_SECONDS, activity.FIELD_HOST: 0.0}
    assert activity.endReasonFor(stays, empty, now) == parties.END_EMPTY
    # An unanswered question ends an idle party, an answer after it keeps the party.
    asked = now - activity.IDLE_ANSWER_SECONDS
    idle = {**fresh, activity.FIELD_ACTIVE: asked - 1, activity.FIELD_ASKED: asked}
    assert activity.endReasonFor(stays, idle, now) == parties.END_IDLE
    assert activity.endReasonFor(stays, {**idle, activity.FIELD_ACTIVE: asked + 1}, now) is None
    assert activity.closingOf(idle) == {"reason": activity.CLOSING_IDLE, "endsAt": now}
    assert activity.closingOf(finishing)["reason"] == activity.CLOSING_FINISHED
    assert activity.closingOf(fresh) is None


def test_message_budgets_reset_with_their_window():
    holder = {}
    assert all(messages.withinBudget(holder, "chat", 3, 10, now=100.0) for _ in range(3))
    assert not messages.withinBudget(holder, "chat", 3, 10, now=105.0)
    assert messages.withinBudget(holder, "chat", 3, 10, now=110.0)
    assert messages.withinBudget(holder, "reaction", 1, 10, now=105.0), "budgets are counted apart"


def test_numbers_from_clients_must_be_finite():
    assert messages.finiteNumber(1) == 1.0
    for bad in (True, "1", float("nan"), float("inf"), None):
        assert messages.finiteNumber(bad) is None


def test_guests_play_at_most_the_quality_the_host_plays():
    now = 1_000_000.0
    assert guest_playback.tokenExpiry(now) == int(now + records.STREAM_TOKEN_TTL_SECONDS)
    limit = quality.sessionLimit(guest_playback.guestQualityProfile({"quality": "480"}), False)
    assert limit.maxHeight == 480
    assert quality.sessionLimit(guest_playback.guestQualityProfile({"quality": None}), False).maxHeight is None
