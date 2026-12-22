"""Common streaming asset download helpers for updater release fetchers."""

from __future__ import annotations

import tempfile
import threading
from pathlib import Path

from vibesensor.updates.http_client import stream_http_response

__all__ = ["DownloadStoppedError", "download_release_asset"]


_CHUNK_BYTES = 1024 * 1024


class DownloadStoppedError(Exception):
    """The caller asked a running download to stop (its update was cancelled)."""


def download_release_asset(
    *,
    headers: dict[str, str],
    url: str,
    dest: Path,
    timeout_s: float,
    max_bytes: int,
    size_limit_message: str,
    stop: threading.Event | None = None,
) -> None:
    """Stream a GitHub release asset to *dest* with temp-file cleanup and a size bound.

    *stop* is checked before each chunk: once it is set the download ends with
    :class:`DownloadStoppedError` within one chunk or one read timeout
    (*timeout_s*), and the partial file is removed.
    """

    dest.parent.mkdir(parents=True, exist_ok=True)
    with (
        stream_http_response(
            url,
            headers=headers,
            timeout_s=timeout_s,
            context="release asset",
            require_https=True,
        ) as response,
        # Removed when the block ends, unless it was moved to *dest*.
        tempfile.NamedTemporaryFile(
            dir=dest.parent, suffix=".dl_tmp", delete_on_close=False
        ) as partial,
    ):
        total = 0
        for chunk in response.iter_bytes(chunk_size=_CHUNK_BYTES):
            if stop is not None and stop.is_set():
                raise DownloadStoppedError(f"download of {dest.name} stopped")
            total += len(chunk)
            if total > max_bytes:
                raise ValueError(size_limit_message)
            partial.write(chunk)
        partial.close()
        Path(partial.name).replace(dest)
