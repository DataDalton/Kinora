"""
Answers requests whose integer parameters fall outside what PostgreSQL integer columns hold.

FastAPI accepts integers of any size, so an id past the int4 range reaches asyncpg, which
refuses to encode it, or PostgreSQL, which refuses to cast it. Either way the route would
answer 500. The handler here turns that refusal into 404 for a path parameter, since no row
can have that id, and 422 for a query parameter. A refusal with no oversized integer in the
request comes from the server's own values, so it is raised again and stays a 500.
"""

import re
from typing import Iterable, Optional

from asyncpg.exceptions import DataError, NumericValueOutOfRangeError
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

INT4_MIN = -(2**31)
INT4_MAX = 2**31 - 1

_integerText = re.compile(r"[+-]?\d+")


def isOutOfInt4Range(text: str) -> bool:
    """True when the text is a whole number that an int4 column cannot hold."""
    text = text.strip()
    if not _integerText.fullmatch(text):
        return False
    value = int(text)
    return value < INT4_MIN or value > INT4_MAX


def firstOversized(items: Iterable[tuple[str, str]]) -> Optional[str]:
    """The name of the first parameter whose value is an integer past the int4 range."""
    for name, value in items:
        if isinstance(value, str) and isOutOfInt4Range(value):
            return name
    return None


def outOfRangeResponse(request: Request) -> Optional[JSONResponse]:
    """The response for a request carrying an oversized integer, or None when it carries none."""
    pathName = firstOversized((name, str(value)) for name, value in request.path_params.items())
    if pathName:
        return JSONResponse(status_code=404, content={"detail": "Not found"})
    queryName = firstOversized(request.query_params.multi_items())
    if queryName:
        return JSONResponse(
            status_code=422,
            content={
                "detail": [
                    {
                        "type": "less_than_equal",
                        "loc": ["query", queryName],
                        "msg": f"Input should be between {INT4_MIN} and {INT4_MAX}",
                    }
                ]
            },
        )
    return None


async def handleOutOfRange(request: Request, error: Exception):
    # asyncpg raises DataError for every argument it cannot encode and PostgreSQL for every bad value.
    # Only integer range refusals apply here.
    isRangeRefusal = isinstance(error, NumericValueOutOfRangeError) or "out of int" in str(error)
    response = outOfRangeResponse(request) if isRangeRefusal else None
    if response is None:
        raise error
    return response


def installIntegerRangeHandlers(app: FastAPI) -> None:
    """Map integer range refusals from asyncpg and PostgreSQL caused by request input to 404 or 422."""
    app.add_exception_handler(DataError, handleOutOfRange)
