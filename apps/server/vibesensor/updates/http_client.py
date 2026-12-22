"""Canonical outbound HTTP helpers for updater and release runtime flows.

Keep updater-owned HTTP call sites on these helpers so timeout, redirect,
status, and error mapping stay consistent instead of re-creating low-level
client plumbing at each boundary.

``httpx`` is imported inside the functions: the server imports this module at
start, and importing httpx takes about a second on the Pi.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

import msgspec

if TYPE_CHECKING:
    import httpx

__all__ = ["read_json_response", "read_text_response", "stream_http_response"]


def _http_error_as_oserror(exc: httpx.HTTPError, *, context: str, url: str) -> OSError:
    import httpx

    if isinstance(exc, httpx.HTTPStatusError):
        diagnostic = _status_error_diagnostic(exc.response)
        return OSError(
            f"{context} request failed with HTTP {exc.response.status_code}: {url}{diagnostic}"
        )
    return OSError(f"{context} request failed for {url}: {exc}")


def _status_error_diagnostic(response: httpx.Response) -> str:
    parts = []
    body = _response_body_excerpt(response)
    if body:
        parts.append(f"body={body!r}")
    headers = _diagnostic_headers(response.headers)
    if headers:
        parts.append(f"headers={headers}")
    if not parts:
        return ""
    return f" ({'; '.join(parts)})"


def _response_body_excerpt(response: httpx.Response, *, limit: int = 500) -> str:
    import httpx

    try:
        text = response.text
    except httpx.ResponseNotRead:
        return ""
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    return f"{text[: limit - 3]}..."


def _diagnostic_headers(headers: httpx.Headers) -> dict[str, str]:
    names = (
        "x-github-request-id",
        "x-ratelimit-limit",
        "x-ratelimit-remaining",
        "x-ratelimit-used",
        "x-ratelimit-reset",
        "retry-after",
    )
    return {name: value for name in names if (value := headers.get(name))}


@contextmanager
def stream_http_response(
    url: str,
    *,
    method: str = "GET",
    headers: Mapping[str, str] | None = None,
    content: bytes | None = None,
    timeout_s: float,
    context: str,
    require_https: bool = False,
    raise_for_status: bool = True,
) -> Iterator[httpx.Response]:
    """Send a request and yield its response before the body is read.

    Connection failures and, with *raise_for_status*, HTTP error statuses raise
    ``OSError``; *context* names the operation in the message.
    """
    import httpx

    if require_https and not url.startswith("https://"):
        raise ValueError(f"Refusing non-HTTPS URL for {context}: {url}")
    try:
        with (
            httpx.Client(follow_redirects=True, timeout=timeout_s) as client,
            client.stream(method, url, headers=headers, content=content) as response,
        ):
            if raise_for_status and response.is_error:
                response.read()  # the error body goes into the message
            if raise_for_status:
                response.raise_for_status()
            yield response
    except httpx.HTTPError as exc:
        raise _http_error_as_oserror(exc, context=context, url=url) from exc


def read_json_response[T](
    url: str,
    *,
    response_type: type[T] | Any = Any,
    method: str = "GET",
    headers: Mapping[str, str] | None = None,
    content: bytes | None = None,
    timeout_s: float,
    context: str,
    require_https: bool = False,
) -> T:
    """Send a request and decode its JSON body into *response_type*."""
    with stream_http_response(
        url,
        method=method,
        headers=headers,
        content=content,
        timeout_s=timeout_s,
        context=context,
        require_https=require_https,
    ) as response:
        body = response.read()
    try:
        payload: T = msgspec.json.decode(body, type=response_type)
    except msgspec.DecodeError as exc:
        raise ValueError(f"{context} returned invalid JSON: {exc}") from exc
    return payload


def read_text_response(url: str, *, timeout_s: float, context: str) -> tuple[int, str]:
    """GET *url* and return its HTTP status, whatever it is, and its decoded body."""
    with stream_http_response(
        url, timeout_s=timeout_s, context=context, raise_for_status=False
    ) as response:
        response.read()
        return response.status_code, response.text
