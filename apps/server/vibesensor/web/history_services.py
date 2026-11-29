"""History delivery services: validate against the response models and package the export."""

from __future__ import annotations

import asyncio
import shutil
import tempfile
import zipfile
from collections.abc import Callable
from typing import TYPE_CHECKING, cast

from pydantic import TypeAdapter

from vibesensor.common.time_utils import now_in_time_zone
from vibesensor.history.exports import (
    EXPORT_SPOOL_THRESHOLD,
    HistoryExportContext,
    HistoryExportDownload,
    HistoryExportService,
)
from vibesensor.history.projection import (
    build_projected_run_details_json,
    project_history_run_record,
)
from vibesensor.history.runs import HistoryRunService
from vibesensor.report.history_insights import build_history_insights
from vibesensor.web.models.history import (
    DeleteHistoryRunResponse,
    HistoryInsightsResponse,
    HistoryListEntryResponse,
    HistoryRunResponse,
)

if TYPE_CHECKING:
    from vibesensor.settings.car_settings import CarSettingsService

_HISTORY_INSIGHTS_ADAPTER = TypeAdapter(HistoryInsightsResponse)

__all__ = ["ProjectedHistoryExportService", "ProjectedHistoryRunService"]


class ProjectedHistoryRunService:
    """Adapter that turns the history service's results into the HTTP response models."""

    __slots__ = ("_current_car_reader", "_service", "_speed_unit")

    def __init__(
        self,
        service: HistoryRunService,
        current_car_reader: CarSettingsService | None = None,
        *,
        speed_unit: Callable[[], str] = lambda: "kmh",
    ) -> None:
        self._service = service
        self._current_car_reader = current_car_reader
        # The user's speed unit setting; speeds in the server's texts render in it.
        self._speed_unit = speed_unit

    async def list_runs(self) -> list[HistoryListEntryResponse]:
        return [
            HistoryListEntryResponse.model_validate(entry.to_json_object())
            for entry in await self._service.list_runs()
        ]

    async def get_run(self, run_id: str) -> HistoryRunResponse:
        return HistoryRunResponse.model_validate(
            project_history_run_record(await self._service.get_run(run_id))
        )

    async def get_insights(
        self,
        run_id: str,
        requested_lang: str | None = None,
    ) -> HistoryInsightsResponse | None:
        analysis = await self._service.get_insights(run_id)
        if analysis is None:
            return None
        insights = build_history_insights(
            analysis,
            lang=requested_lang,
            speed_unit=self._speed_unit(),
            current_car_reader=self._current_car_reader,
        )
        validated = _HISTORY_INSIGHTS_ADAPTER.validate_python(insights)
        return cast(
            HistoryInsightsResponse,
            _HISTORY_INSIGHTS_ADAPTER.dump_python(validated, mode="json"),
        )

    async def delete_run(self, run_id: str) -> DeleteHistoryRunResponse:
        return DeleteHistoryRunResponse.model_validate(await self._service.delete_run(run_id))


class ProjectedHistoryExportService:
    """Adapter that packages projected history exports for HTTP delivery.

    ZIP entry times have no zone, so they are the export time in the browser's
    zone (*time_zone*, else UTC), never the Pi's local zone or a file's mtime
    (which an unset clock may have stamped).
    """

    __slots__ = ("_service", "_time_zone")

    def __init__(
        self,
        service: HistoryExportService,
        *,
        time_zone: Callable[[], str | None] = lambda: None,
    ) -> None:
        self._service = service
        self._time_zone = time_zone

    async def build_export(self, run_id: str) -> HistoryExportDownload:
        context = await self._service.build_export_context(run_id)
        return await asyncio.to_thread(self._build_export_download, context)

    def _build_export_download(self, context: HistoryExportContext) -> HistoryExportDownload:
        spool: tempfile.SpooledTemporaryFile[bytes] = tempfile.SpooledTemporaryFile(
            max_size=EXPORT_SPOOL_THRESHOLD,
            dir=str(context.spool_dir),
        )
        download_built = False
        date_time = now_in_time_zone(self._time_zone()).timetuple()[:6]

        def entry(name: str, file_size: int = 0) -> zipfile.ZipInfo:
            info = zipfile.ZipInfo(name, date_time=date_time)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            info.file_size = file_size
            return info

        try:
            with zipfile.ZipFile(spool, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
                context.windows_csv_spool.seek(0)
                with archive.open(
                    entry(f"{context.safe_name}_analysis_windows.csv"), mode="w"
                ) as windows_csv:
                    shutil.copyfileobj(context.windows_csv_spool, windows_csv)
                for path in context.raw_capture_files:
                    with (
                        path.open("rb") as source,
                        archive.open(
                            entry(f"raw-capture/{path.name}", path.stat().st_size), mode="w"
                        ) as target,
                    ):
                        shutil.copyfileobj(source, target)
                archive.writestr(
                    entry(f"{context.safe_name}.json"),
                    build_projected_run_details_json(
                        context.run,
                        sample_count=context.sample_count,
                        run_id=context.run_id,
                    ),
                )
            file_size = spool.seek(0, 2)
            spool.seek(0)
            download_built = True
            return HistoryExportDownload(
                filename=f"{context.safe_name}.zip",
                file_size=file_size,
                spool=spool,
            )
        finally:
            if not download_built:
                spool.close()
            context.windows_csv_spool.close()
