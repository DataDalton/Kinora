"""Integer ids past what PostgreSQL integer columns hold answer 404 or 422, never a server error."""

import asyncpg
import pytest
from starlette.requests import Request

from app.core.integer_range import handleOutOfRange, isOutOfInt4Range
from tests.integration.apiSupport import systemAdminClient  # noqa: F401

OVERSIZED = [2**31, 2**63 + 5, -(2**31) - 1]


@pytest.mark.parametrize("value", OVERSIZED)
@pytest.mark.parametrize(
    "method, path",
    [
        ("GET", "/users/{id}"),
        ("DELETE", "/users/{id}"),
        ("GET", "/movies/{id}"),
        ("GET", "/shows/{id}/seasons"),
        ("DELETE", "/2fa/webauthn/credentials/{id}"),
    ],
)
async def test_an_oversized_path_id_answers_not_found(systemAdminClient, method, path, value):
    response = await systemAdminClient.request(method, path.format(id=value))
    assert response.status_code == 404


@pytest.mark.parametrize("value", OVERSIZED)
async def test_an_oversized_query_id_answers_unprocessable(systemAdminClient, value):
    response = await systemAdminClient.get("/mesh/preview", params={"mesh_id": value})
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["query", "mesh_id"]


async def test_an_in_range_missing_id_still_answers_not_found(systemAdminClient):
    assert (await systemAdminClient.get(f"/users/{2**31 - 1}")).status_code == 404


def _request(path: str, query: str = "") -> Request:
    return Request({"type": "http", "method": "GET", "path": path, "query_string": query.encode(), "headers": []})


async def test_a_range_refusal_without_oversized_input_stays_a_server_error():
    error = asyncpg.exceptions.NumericValueOutOfRangeError("integer out of range")
    with pytest.raises(asyncpg.exceptions.NumericValueOutOfRangeError):
        await handleOutOfRange(_request("/api/v1/stats", "page=2"), error)


async def test_other_data_errors_are_not_mapped():
    error = asyncpg.exceptions.DataError("invalid input for query argument $1: 'x' (expected str)")
    request = _request("/api/v1/stats", f"page={2**40}")
    with pytest.raises(asyncpg.exceptions.DataError):
        await handleOutOfRange(request, error)


@pytest.mark.parametrize(
    "text, expected",
    [("2147483647", False), ("2147483648", True), ("-2147483649", True), ("abc", False), ("12.5", False)],
)
def test_out_of_int4_range(text, expected):
    assert isOutOfInt4Range(text) is expected
