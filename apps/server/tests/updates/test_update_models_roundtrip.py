"""Round-trip and edge-case tests for the updater status msgspec codec."""

from __future__ import annotations

import re

import msgspec
import pytest

from vibesensor.updates.models import (
    UpdateIssue,
    UpdateJobStatus,
    UpdatePhase,
    UpdateRuntimeDetails,
    UpdateState,
    UpdateTerminalState,
    UpdateTransport,
)
from vibesensor.updates.status.payload_codec import (
    update_status_from_json,
    update_status_to_builtins,
)


class TestUpdateJobStatusRoundTrip:
    """Payload round-trip tests for the updater status codec."""

    def test_to_builtins_from_builtins_round_trip(self) -> None:
        """A fully populated status must survive a msgspec builtins round trip."""
        original = UpdateJobStatus(
            state=UpdateState.failed,
            phase=UpdatePhase.installing,
            transport=UpdateTransport.usb_internet,
            started_at=1_700_000_000.0,
            finished_at=1_700_000_120.0,
            last_success_at=1_699_999_000.0,
            phase_started_at=1_700_000_005.0,
            updated_at=1_700_000_060.0,
            ssid=None,
            uplink_interface="usb0",
            issues=[
                UpdateIssue(phase="installing", message="Wheel failed", detail="rc=1"),
                UpdateIssue(phase="restoring_hotspot", message="No AP"),
            ],
            log_tail=["line1", "line2", "line3"],
            exit_code=1,
            terminal_state=UpdateTerminalState.workflow_failed,
            runtime=UpdateRuntimeDetails(version="1.2.3", assets_verified=True),
        )
        restored = update_status_from_json(msgspec.json.encode(update_status_to_builtins(original)))

        assert restored == original

    def test_wifi_status_with_an_ssid_round_trips(self) -> None:
        original = UpdateJobStatus(
            state=UpdateState.success,
            phase=UpdatePhase.done,
            started_at=1_700_000_000.0,
            finished_at=1_700_000_060.0,
            last_success_at=1_700_000_060.0,
            ssid="CorpNet",
            exit_code=0,
            terminal_state=UpdateTerminalState.success,
        )

        restored = update_status_from_json(msgspec.json.encode(update_status_to_builtins(original)))

        assert restored == original

    @pytest.mark.parametrize(
        "raw",
        [
            pytest.param(b"{}", id="empty-payload"),
            pytest.param(
                msgspec.json.encode(update_status_to_builtins(UpdateJobStatus())),
                id="encoded-default",
            ),
        ],
    )
    def test_a_blank_payload_decodes_to_the_idle_default(self, raw: bytes) -> None:
        assert update_status_from_json(raw) == UpdateJobStatus()

    def test_from_payload_truncates_log_tail_to_50_lines(self) -> None:
        """Decoding must honour the updater log-tail limit of 50 lines."""
        long_tail = [f"log-line-{i}" for i in range(200)]
        data = {
            "state": "failed",
            "phase": "installing",
            "log_tail": long_tail,
        }
        status = update_status_from_json(msgspec.json.encode(data))

        # Only the last 50 lines should be kept.
        assert len(status.log_tail) == 50
        assert status.log_tail[-1] == "log-line-199"
        assert status.log_tail[0] == "log-line-150"

    def test_to_payload_truncates_log_tail_to_last_50_lines(self) -> None:
        status = UpdateJobStatus(log_tail=[f"log-line-{i}" for i in range(80)])

        payload = update_status_to_builtins(status)

        assert payload["log_tail"] == [f"log-line-{i}" for i in range(30, 80)]

    @pytest.mark.parametrize(
        ("payload", "expected_message"),
        [
            pytest.param({"state": "broken"}, "Invalid enum value 'broken'", id="bad-state"),
            pytest.param({"phase": "broken"}, "Invalid enum value 'broken'", id="bad-phase"),
            pytest.param(
                {"transport": "broken"},
                "Invalid enum value 'broken'",
                id="bad-transport",
            ),
            pytest.param({"state": 7}, r"Expected `str`, got `int`", id="non-string-state"),
        ],
    )
    def test_from_payload_rejects_invalid_enum_values(
        self,
        payload: dict[str, object],
        expected_message: str,
    ) -> None:
        with pytest.raises(msgspec.ValidationError, match=expected_message):
            update_status_from_json(msgspec.json.encode(payload))

    def test_finished_at_must_not_precede_started_at(self) -> None:
        with pytest.raises(
            ValueError,
            match="finished_at must be greater than or equal to started_at",
        ):
            UpdateJobStatus(
                state=UpdateState.success,
                phase=UpdatePhase.done,
                started_at=20.0,
                finished_at=10.0,
            )

    @pytest.mark.parametrize(
        ("payload", "path"),
        [
            pytest.param({"started_at": "10.5"}, "$.started_at", id="numeric-text-timestamp"),
            pytest.param({"phase_started_at": "12.25"}, "$.phase_started_at", id="phase-text"),
            pytest.param({"ssid": 123}, "$.ssid", id="numeric-ssid"),
            pytest.param({"uplink_interface": ["usb0"]}, "$.uplink_interface", id="list-iface"),
            pytest.param({"issues": ["bad"]}, "$.issues[0]", id="string-issue"),
            pytest.param(
                {"issues": [{"phase": "downloading", "message": "warn", "detail": 99}]},
                "$.issues[0].detail",
                id="numeric-issue-detail",
            ),
            pytest.param({"log_tail": ["ok", 7, None]}, "$.log_tail[1]", id="mixed-log-tail"),
            pytest.param({"exit_code": "5"}, "$.exit_code", id="text-exit-code"),
            pytest.param({"runtime": {"version": 9}}, "$.runtime.version", id="numeric-version"),
            pytest.param({"runtime": {"commit": None}}, "$.runtime.commit", id="null-commit"),
            pytest.param(
                {"runtime": {"assets_verified": 1}},
                "$.runtime.assets_verified",
                id="int-flag",
            ),
            pytest.param(
                {"runtime": {"has_packaged_static": "true"}},
                "$.runtime.has_packaged_static",
                id="text-flag",
            ),
        ],
    )
    def test_from_payload_rejects_each_legacy_field_shape(
        self,
        payload: dict[str, object],
        path: str,
    ) -> None:
        with pytest.raises(msgspec.ValidationError, match=re.escape(f"at `{path}`")):
            update_status_from_json(msgspec.json.encode(payload))

    def test_from_payload_accepts_canonical_runtime_flags(self) -> None:
        status = update_status_from_json(
            msgspec.json.encode(
                {
                    "runtime": {
                        "assets_verified": True,
                        "has_packaged_static": True,
                    },
                },
            )
        )

        assert status.runtime == UpdateRuntimeDetails(
            assets_verified=True,
            has_packaged_static=True,
        )
