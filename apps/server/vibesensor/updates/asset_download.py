"""Common streaming asset download helpers for updater release fetchers."""

from __future__ import annotations

import contextlib
import os
import tempfile
import threading
from pathlib import Path

from vibesensor.updates.http_client import stream_http_response

__all__ = ["DownloadStoppedError", "download_release_asset"]


class DownloadStoppedError(Exception):
    """The caller asked a running download to stop (its update was cancelled)."""


def download_release_asset(
    *,
    headers: dict[str, str],
    url: str,
    dest: Path,
    timeout_s: float,
    max_bytes: int,
    chunk_size: int,
    size_limit_message: str,
    temp_suffix: str = ".dl_tmp",
    stop: threading.Event | None = None,
) -> None:
    """Stream a GitHub release asset to *dest* with temp-file cleanup and a size bound.

    *stop* is checked before each chunk: once it is set the download ends with
    :class:`DownloadStoppedError` within one chunk or one read timeout
    (*timeout_s*), and the partial file is removed.
    """

    dest.parent.mkdir(parents=True, exist_ok=True)
    with stream_http_response(
        url,
        headers=headers,
        timeout_s=timeout_s,
        context="release asset",
        require_https=True,
    ) as resp:
        tmp_fd, tmp_path = tempfile.mkstemp(dir=str(dest.parent), suffix=temp_suffix)
        fdopen_ok = False
        downloaded = False
        try:
            total = 0
            with os.fdopen(tmp_fd, "wb") as tmp_f:
                fdopen_ok = True
                for chunk in resp.iter_bytes(chunk_size=chunk_size):
                    if stop is not None and stop.is_set():
                        raise DownloadStoppedError(f"download of {dest.name} stopped")
                    total += len(chunk)
                    if total > max_bytes:
                        raise ValueError(size_limit_message)
                    tmp_f.write(chunk)
            Path(tmp_path).replace(dest)
            downloaded = True
        finally:
            if not fdopen_ok:
                with contextlib.suppress(OSError):
                    os.close(tmp_fd)
            if not downloaded:
                with contextlib.suppress(OSError):
                    Path(tmp_path).unlink()
