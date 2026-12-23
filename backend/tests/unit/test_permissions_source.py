"""Permission definitions, implications, media type map, account limits and 2FA codes each come from one place."""

from datetime import datetime, timezone

import pydantic
import pytest

from app.core.permissions import (
    DEFAULT_GROUPS,
    FIRST_USER_GROUP,
    MEDIA_PERMISSION_PREFIX,
    PERMISSION_HIERARCHY,
    PERMISSIONS,
    SELF_REGISTERED_GROUP,
    canApproveRequestsWith,
    canRequestMediaWith,
    expandPermissions,
    impliedPermissions,
    mediaPermission,
    unknownPermissions,
)
from app.core.two_factor import BACKUP_CODE_COUNT, BACKUP_CODE_LENGTH, generate_backup_codes, normalizeCode
from app.schemas.user import AccountRules, CurrentUser, UserCreate, UserWithPermissions


def test_every_name_the_hierarchy_and_groups_use_is_defined():
    named = set(PERMISSION_HIERARCHY)
    for children in PERMISSION_HIERARCHY.values():
        named.update(children)
    for group in DEFAULT_GROUPS:
        named.update(group["permissions"])
    assert unknownPermissions(named) == []


def test_administrator_implies_every_other_permission():
    assert expandPermissions({"system.admin"}) == set(PERMISSIONS)


def test_self_registered_accounts_can_watch_and_request_and_change_nothing():
    groups = {group["name"]: group for group in DEFAULT_GROUPS}
    assert FIRST_USER_GROUP in groups
    held = expandPermissions(set(groups[SELF_REGISTERED_GROUP]["permissions"]))
    assert {"movies.view", "movies.play", "movies.request"} <= held
    assert not [name for name in held if name.startswith("system.") or name.endswith((".manage", ".approve"))]


@pytest.mark.parametrize("prefix", sorted(set(MEDIA_PERMISSION_PREFIX.values())))
def test_request_and_download_imply_view(prefix):
    assert f"{prefix}.view" in impliedPermissions(f"{prefix}.request")
    assert f"{prefix}.view" in impliedPermissions(f"{prefix}.download")


@pytest.mark.parametrize("prefix", sorted(set(MEDIA_PERMISSION_PREFIX.values())))
def test_manage_implies_neither_request_nor_approve(prefix):
    implied = impliedPermissions(f"{prefix}.manage")
    assert f"{prefix}.request" not in implied
    assert f"{prefix}.approve" not in implied


def test_requests_manage_approves_every_media_type():
    implied = impliedPermissions("requests.manage")
    for prefix in set(MEDIA_PERMISSION_PREFIX.values()):
        assert f"{prefix}.approve" in implied


@pytest.mark.parametrize(
    "mediaType, expected",
    [
        ("movie", "movies.approve"),
        ("Movies", "movies.approve"),
        ("episode", "shows.approve"),
        ("album", "music.approve"),
        ("track", "music.approve"),
        ("podcast", "system.admin"),
        (None, "system.admin"),
    ],
)
def test_media_type_names_map_to_one_permission(mediaType, expected):
    assert mediaPermission(mediaType, "approve") == expected


def test_approver_and_requester_capabilities_read_the_expanded_permissions():
    assert canApproveRequestsWith(expandPermissions({"requests.manage"}))
    assert canApproveRequestsWith({"anime.approve"})
    assert not canApproveRequestsWith({"movies.manage"})
    assert canRequestMediaWith({"music.request"})
    assert not canRequestMediaWith({"music.view"})


def test_current_user_serves_the_capabilities_and_the_map():
    now = datetime.now(timezone.utc)
    user = UserWithPermissions(
        id=1,
        username="approver",
        is_active=True,
        permissions=sorted(expandPermissions({"requests.manage"})),
        created_at=now,
        updated_at=now,
    )
    current = CurrentUser.fromUser(user).model_dump()
    assert current["canApproveRequests"] is True
    assert current["canRequestMedia"] is False
    assert current["mediaPermissionPrefixes"] == MEDIA_PERMISSION_PREFIX


def test_account_rules_are_the_limits_the_schemas_enforce():
    rules = AccountRules()
    UserCreate(username="u" * rules.usernameMinLength, password="p" * rules.passwordMinLength)
    with pytest.raises(pydantic.ValidationError):
        UserCreate(username="u" * rules.usernameMinLength, password="p" * (rules.passwordMinLength - 1))
    with pytest.raises(pydantic.ValidationError):
        UserCreate(username="u" * (rules.usernameMaxLength + 1), password="p" * rules.passwordMinLength)


def test_backup_codes_have_the_declared_length_and_alphabet():
    codes = generate_backup_codes()
    assert len(codes) == BACKUP_CODE_COUNT
    for code in codes:
        assert len(code) == BACKUP_CODE_LENGTH
        assert code == code.upper()
        int(code, 16)


def test_typed_codes_lose_spaces_and_dashes_and_gain_uppercase():
    assert normalizeCode(" ab12-cd34 ") == "AB12CD34"


PLAY_PREFIXES = ("movies", "shows", "anime", "music")


@pytest.mark.parametrize("prefix", PLAY_PREFIXES)
def test_play_implies_view_and_manage_implies_play(prefix):
    assert f"{prefix}.play" in PERMISSIONS
    assert impliedPermissions(f"{prefix}.play") == [f"{prefix}.view"]
    assert f"{prefix}.play" in impliedPermissions(f"{prefix}.manage")


@pytest.mark.parametrize("prefix", PLAY_PREFIXES)
def test_request_download_and_approve_do_not_imply_play(prefix):
    for action in ("request", "download", "approve"):
        assert f"{prefix}.play" not in impliedPermissions(f"{prefix}.{action}")


def test_transcode_is_defined_and_implied_only_by_the_administrator():
    assert "playback.transcode" in PERMISSIONS
    holders = [name for name in PERMISSION_HIERARCHY if "playback.transcode" in expandPermissions({name})]
    assert holders == ["system.admin"]


@pytest.mark.parametrize("group", DEFAULT_GROUPS, ids=lambda group: group["name"])
def test_default_groups_play_every_library_they_view_and_may_transcode(group):
    expanded = expandPermissions(set(group["permissions"]))
    for prefix in PLAY_PREFIXES:
        if f"{prefix}.view" in expanded:
            assert f"{prefix}.play" in expanded, (group["name"], prefix)
    assert "playback.transcode" in expanded
