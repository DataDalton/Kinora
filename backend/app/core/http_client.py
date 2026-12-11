from curl_cffi.requests import AsyncSession, Response
from typing import Optional, Any, Callable, TypeVar
from functools import wraps
from time import monotonic
import asyncio

# Type variable for generic return types
T = TypeVar("T")

# Global shared HTTP client
_client: Optional[AsyncSession] = None

# Retry configuration
RETRY_MAX_ATTEMPTS = 3
RETRY_INITIAL_BACKOFF = 0.5
RETRY_BACKOFF_MULTIPLIER = 2.0
RETRY_MAX_BACKOFF = 8.0
RETRY_STATUS_CODES = {408, 429, 500, 502, 503, 504}


def isConnectionFailure(error: BaseException) -> bool:
    """True for an error that means the host was not reached or did not answer in time."""
    if isinstance(error, (ConnectionError, TimeoutError, OSError)):
        return True
    # curl_cffi raises its own error types, named by their message.
    text = str(error).lower()
    return "timeout" in text or "connection" in text or "refused" in text


# How long requests to a service fail at once after one could not reach it through all its retries.
# A monitor pass makes its calls one after another, so while a service is down, during a VPN
# reconnect or a restart, the pass ends after one retry chain instead of one per call. Passes run
# further apart than this, so each one tries again.
UNREACHABLE_HOLD_SECONDS = 5.0


class UnreachableHold:
    """Sends requests to one service, failing them at once for a while after one could not reach it."""

    def __init__(self, service: str):
        self.service = service
        self.until = 0.0

    async def send(self, request: Callable[..., Any], url: str, **kwargs: Any) -> Any:
        if monotonic() < self.until:
            raise ConnectionError(f"{self.service} could not be reached moments ago")
        try:
            return await request(url, **kwargs)
        except Exception as e:
            if isConnectionFailure(e):
                self.until = monotonic() + UNREACHABLE_HOLD_SECONDS
            raise


def retryWithBackoff(func: Callable[..., T]) -> Callable[..., T]:
    """
    Decorator that adds retry logic with exponential backoff.
    Retries on connection errors, timeouts, and specific HTTP status codes.
    """

    @wraps(func)
    async def wrapper(*args: Any, **kwargs: Any) -> T:
        backoff = RETRY_INITIAL_BACKOFF

        for attempt in range(RETRY_MAX_ATTEMPTS):
            lastAttempt = attempt == RETRY_MAX_ATTEMPTS - 1
            try:
                response = await func(*args, **kwargs)
            except Exception as e:
                if lastAttempt or not isConnectionFailure(e):
                    raise
                print(f"Connection error: {e} - retrying in {backoff}s (attempt {attempt + 1}/{RETRY_MAX_ATTEMPTS})")
            else:
                # Check if response status code should trigger retry
                if lastAttempt or getattr(response, "status_code", None) not in RETRY_STATUS_CODES:
                    return response
                print(
                    f"HTTP {response.status_code} - retrying in {backoff}s (attempt {attempt + 1}/{RETRY_MAX_ATTEMPTS})"
                )
            await asyncio.sleep(backoff)
            backoff = min(backoff * RETRY_BACKOFF_MULTIPLIER, RETRY_MAX_BACKOFF)

    return wrapper


# Default headers for API requests
DEFAULT_HEADERS = {
    "User-Agent": "Kinora/1.0",
    "Accept": "application/json",
}

# HTTP/3 with automatic fallback to HTTP/2 and HTTP/1.1
HTTP_VERSION = "v3"


async def get_http_client() -> AsyncSession:
    """
    Get shared async HTTP client with connection pooling.
    Uses HTTP/3 by default with automatic fallback to HTTP/2.
    """
    global _client

    if _client is None:
        _client = AsyncSession(
            headers=DEFAULT_HEADERS,
            timeout=30.0,
            allow_redirects=True,
            max_redirects=10,
            max_clients=100,
        )

    return _client


async def close_http_client():
    """Close the shared HTTP client. Call on application shutdown."""
    global _client

    if _client is not None:
        await _client.close()
        _client = None


def _indexer_kwargs(kwargs: dict) -> dict:
    """
    Route a request through INDEXER_PROXY_URL when one is set. HTTP/3 runs over UDP and
    cannot pass through an HTTP proxy, so proxied requests use HTTP/2.
    """
    from app.core.config import settings

    if settings.INDEXER_PROXY_URL:
        kwargs.setdefault("proxy", settings.INDEXER_PROXY_URL)
        kwargs["http_version"] = "v2"
    return kwargs


async def indexer_get(url: str, **kwargs: Any) -> Response:
    """GET for indexer sites, through the indexer proxy when one is configured."""
    return await http_get(url, **_indexer_kwargs(kwargs))


def indexer_request_kwargs(**kwargs: Any) -> dict:
    """Request options for code that calls the shared client directly, with the indexer proxy applied."""
    return _indexer_kwargs(kwargs)


@retryWithBackoff
async def http_get(url: str, **kwargs: Any) -> Response:
    """HTTP GET with HTTP/3 priority and automatic retry."""
    client = await get_http_client()
    kwargs.setdefault("http_version", HTTP_VERSION)
    return await client.get(url, **kwargs)


@retryWithBackoff
async def http_post(url: str, **kwargs: Any) -> Response:
    """HTTP POST with HTTP/3 priority and automatic retry."""
    client = await get_http_client()
    kwargs.setdefault("http_version", HTTP_VERSION)
    return await client.post(url, **kwargs)


async def http_put(url: str, **kwargs: Any) -> Response:
    """HTTP PUT with HTTP/3 priority."""
    client = await get_http_client()
    kwargs.setdefault("http_version", HTTP_VERSION)
    return await client.put(url, **kwargs)


async def http_patch(url: str, **kwargs: Any) -> Response:
    """HTTP PATCH with HTTP/3 priority."""
    client = await get_http_client()
    kwargs.setdefault("http_version", HTTP_VERSION)
    return await client.patch(url, **kwargs)


async def http_delete(url: str, **kwargs: Any) -> Response:
    """HTTP DELETE with HTTP/3 priority."""
    client = await get_http_client()
    kwargs.setdefault("http_version", HTTP_VERSION)
    return await client.delete(url, **kwargs)


async def http_head(url: str, **kwargs: Any) -> Response:
    """HTTP HEAD with HTTP/3 priority."""
    client = await get_http_client()
    kwargs.setdefault("http_version", HTTP_VERSION)
    return await client.head(url, **kwargs)


async def http_request(method: str, url: str, **kwargs: Any) -> Response:
    """Generic HTTP request with HTTP/3 priority."""
    client = await get_http_client()
    kwargs.setdefault("http_version", HTTP_VERSION)
    return await client.request(method, url, **kwargs)
