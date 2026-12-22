"""In-memory PDF cache plus per-key build coordination for history reports."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import Callable
from weakref import WeakValueDictionary

__all__ = ["HistoryReportPdfCache", "ReportPdfCacheKey"]

REPORT_PDF_CACHE_MAX_ENTRIES = 16
REPORT_PDF_CACHE_MAX_BYTES = 16 * 1024 * 1024

type ReportPdfCacheKey = tuple[str, str, str | None, str | None, str]
"""``(run_id, language, analysis_completed_at, time_zone, speed_unit)``.

A re-analysis invalidates the PDF; another display time zone or speed unit
setting renders a new one.
"""


class HistoryReportPdfCache:
    """LRU PDF cache; concurrent callers for one key wait for a single build."""

    __slots__ = ("_build_locks", "_entries", "_max_bytes", "_max_entries")

    def __init__(
        self,
        *,
        max_entries: int = REPORT_PDF_CACHE_MAX_ENTRIES,
        max_bytes: int = REPORT_PDF_CACHE_MAX_BYTES,
    ) -> None:
        self._entries: OrderedDict[ReportPdfCacheKey, bytes] = OrderedDict()
        # A lock lives as long as a caller holds it or waits for it.
        self._build_locks: WeakValueDictionary[ReportPdfCacheKey, asyncio.Lock] = (
            WeakValueDictionary()
        )
        self._max_entries = max_entries
        self._max_bytes = max_bytes

    def get(self, cache_key: ReportPdfCacheKey) -> bytes | None:
        """Return a cached PDF and refresh its LRU position."""
        cached_pdf = self._entries.get(cache_key)
        if cached_pdf is not None:
            self._entries.move_to_end(cache_key)
        return cached_pdf

    async def get_or_build(
        self,
        cache_key: ReportPdfCacheKey,
        build_pdf: Callable[[], bytes],
    ) -> bytes:
        """Reuse or build a cached PDF while serializing concurrent builds per key."""
        async with self._build_locks.setdefault(cache_key, asyncio.Lock()):
            pdf = self.get(cache_key)
            if pdf is None:
                pdf = await asyncio.to_thread(build_pdf)
                self._put(cache_key, pdf)
            return pdf

    def _put(self, cache_key: ReportPdfCacheKey, pdf: bytes) -> None:
        """Keep *pdf*, dropping the least recently used ones over the budget."""
        if len(pdf) > self._max_bytes:
            return
        self._entries[cache_key] = pdf
        while (
            len(self._entries) > self._max_entries
            or sum(map(len, self._entries.values())) > self._max_bytes
        ):
            self._entries.popitem(last=False)
