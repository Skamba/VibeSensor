#!/usr/bin/env python3
"""Rename "client" (meaning a sensor node) to "sensor" across the repository.

Re-runnable: a second run changes nothing. Run from the repository root:

    python tools/dev/rename_client_to_sensor.py            # rename files and text
    python tools/dev/rename_client_to_sensor.py --check    # list what is left to review

How a word containing "client" is decided, first rule that matches:

0. ``PHRASES``, ``FILE_PHRASES`` and ``PHRASE_PATTERNS`` rewrite exact text
   first (paths, routes, "client id" prose, names that would collide);
   ``KEEP_PHRASES`` marks spans that mean another kind of client ("WebSocket
   client", "privileged helper client"), whose words stay.
1. ``KEEP_LINES``: the line holds a stored name (SQLite column, persisted JSON
   key); every word on it stays.
2. ``FILE_WORDS``: this file gives the word its own replacement.
3. ``KEEP_WORDS`` / ``KEEP_WORD_PARTS``: the word names an HTTP, WebSocket,
   gpsd, OBD or helper client, not a sensor.
4. ``WORDS``: the word has a replacement the plain rule would get wrong.
5. A bare ``client``/``clients`` follows the first ``BARE_RULES`` entry that
   matches the file. A file no entry matches is left alone and listed by
   ``--check``.
6. Any other compound word: ``client`` -> ``sensor``, keeping its case.

After a merge that brings new code: run the script, then
``ruff check --fix --select I`` and ``ruff format`` (backend, from
``apps/server``) and ``npm run format`` (UI), then ``--check --collisions``.
Every remaining "client" it prints is either a kept meaning (add a rule here)
or new code to look at. Renaming the stored ``client_*`` sample columns is
undone at the persistence edge by hand (``history/sample_store.py``), not here.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

# Files never rewritten: history (audit reports, the debt log), generated
# files (regenerate them), lock files, and this script.
SKIP = [
    r"^docs/audit/",
    r"^TECHNICAL_DEBT_LOG\.md$",
    r"^tools/dev/rename_client_to_sensor\.py$",
    r"^apps/ui/src/generated/",
    r"^firmware/esp/test/native_support/generated_protocol_contract_fixtures\.h$",
    r"^apps/ui/package-lock\.json$",
    r"^LICENSE$",
    # The stored schema: table and column names stay (no migrations).
    r"^apps/server/vibesensor/history/db_schema\.py$",
]

# old path -> new path (git mv).
MOVES = {
    "apps/server/vibesensor/ingest/client_metadata.py": "apps/server/vibesensor/ingest/sensor_metadata.py",
    "apps/server/vibesensor/ingest/client_payloads.py": "apps/server/vibesensor/ingest/sensor_payloads.py",
    "apps/server/vibesensor/simulator/sim_client.py": "apps/server/vibesensor/simulator/sim_sensor.py",
    "apps/server/vibesensor/web/clients.py": "apps/server/vibesensor/web/sensors.py",
    "apps/server/vibesensor/web/models/clients.py": "apps/server/vibesensor/web/models/sensors.py",
    "apps/ui/src/api/clients.ts": "apps/ui/src/api/sensors.ts",
    "apps/server/tests/ingest/test_client_liveness_policy.py": "apps/server/tests/ingest/test_sensor_liveness_policy.py",
    "apps/server/tests/ingest/test_client_metadata.py": "apps/server/tests/ingest/test_sensor_metadata.py",
    "apps/server/tests/ingest/test_client_name_persistence_errors.py": "apps/server/tests/ingest/test_sensor_name_persistence_errors.py",
    "apps/server/tests/ingest/test_client_name_sanitize.py": "apps/server/tests/ingest/test_sensor_name_sanitize.py",
    "apps/server/tests/ingest/test_client_snapshot_projection.py": "apps/server/tests/ingest/test_sensor_snapshot_projection.py",
    "apps/server/tests/ingest/test_protocol_client_ids.py": "apps/server/tests/ingest/test_protocol_sensor_ids.py",
    "apps/server/tests/simulator/test_sim_client.py": "apps/server/tests/simulator/test_sim_sensor.py",
    "apps/server/tests/test_support/sim_clients.py": "apps/server/tests/test_support/sim_sensors.py",
    "apps/server/tests/web/test_api_ws_health_and_clients.py": "apps/server/tests/web/test_api_ws_health_and_sensors.py",
    "apps/server/tests_e2e/test_e2e_docker_client_locations.py": "apps/server/tests_e2e/test_e2e_docker_sensor_locations.py",
}

# Exact text replaced before words are looked at (module paths, routes, prose
# that would otherwise read "sensor sensors").
PHRASES = [
    ("vibesensor.web.models.clients", "vibesensor.web.models.sensors"),
    ("vibesensor.web.clients", "vibesensor.web.sensors"),
    ("``models.clients``", "``models.sensors``"),
    ("web/models/clients.py", "web/models/sensors.py"),
    ("web/clients.py", "web/sensors.py"),
    ("api/clients.ts", "api/sensors.ts"),
    ("/api/clients", "/api/sensors"),
    ("/api/client-locations", "/api/sensor-locations"),
    ("ESP32 sensor clients", "ESP32 sensors"),
    ("sensor clients", "sensors"),
    ("client sensors", "sensors"),
    ("sensor client ", "sensor "),
    ("sensor's client id", "sensor id"),
    ("client id (MAC)", "sensor id (MAC)"),
    ("client-id", "sensor-id"),
    ("Client-facing sensor location", "Sensor location"),
    ('"client-1"', '"sensor-1"'),
    ("auto-selects-first-client", "auto-selects-first-sensor"),
]

# (file pattern, old, new): exact text replaced in one file before words are
# looked at, where the plain rename would make two names collide.
FILE_PHRASES = [
    (
        r"^apps/ui/src/pages/dashboard/dashboard_store\.ts$",
        "const sensors = clients.value",
        "const sensorStates = clients.value",
    ),
    (
        r"^apps/ui/src/pages/dashboard/dashboard_store\.ts$",
        "##${sensors}`",
        "##${sensorStates}`",
    ),
    (
        r"^apps/ui/src/pages/sensors/placement_model\.ts$",
        "  clients: readonly AdaptedClient[],",
        "  liveClients: readonly AdaptedClient[],",
    ),
    (
        r"^apps/ui/src/pages/sensors/placement_model\.ts$",
        "const sensors = clients.map(",
        "const sensors = liveClients.map(",
    ),
]

# Regex rewrites applied after ``PHRASES``. "client id(s)" prose is always a
# sensor id, also where a file's bare "client" is a sensor index.
PHRASE_PATTERNS = [
    (r"\bclient(\s+)(ids?)\b", r"sensor\1\2"),
]

# Spans that mean another kind of client; the words inside them stay, the rest
# of the line is rewritten as usual.
KEEP_PHRASES = re.compile(
    r"WebSocket (smoke )?clients?\b|helper clients?\b|NTP client\b|client DNS\b"
    r"|client-visible|client-side|third-party clients\b|non-browser local clients\b"
    r"|gpsd-clients\b|clients\.json\b"
)

_SQL = r"\b(SELECT .* FROM|INSERT INTO|UPDATE \w+ SET|DELETE FROM|CREATE TABLE|ALTER TABLE|ON CONFLICT)\b"

# (file pattern, line pattern): every word on a matching line stays.
KEEP_LINES = [
    # SQL against the stored schema.
    (r"^apps/server/vibesensor/history/", _SQL + r".*client|STORED_"),
    (r"^apps/server/tests/", _SQL + r".*client"),
    (
        r"^apps/server/(vibesensor|tests)/",
        r'stored (key|name|column)s? "client|"client" name',
    ),
    # Persisted JSON keys: raw-capture manifest/checkpoint and old run metadata.
    (
        r"^apps/server/vibesensor/(recording/raw_capture|history/raw_capture_store)\.py$",
        r'alias="client_id"',
    ),
    (
        r"^apps/server/vibesensor/recording/run_metadata\.py$",
        r'_text\(payload, "client_(id|name)"\)',
    ),
    # Tests that hand-build stored rows or payloads under their stored names.
    (
        r"^apps/server/tests/recording/test_run_metadata_nested_sections\.py$",
        r'"client_(id|name)": "(Rear|sensor-c)"',
    ),
    (
        r"^apps/server/tests/history/test_history_db_structured_storage\.py$",
        r"t_s, client_id, strength_bucket",
    ),
    (r"^apps/server/tests/recording/test_raw_capture_codec\.py$", r'"client_id"'),
    (r"^docs/history_db_schema\.md$", r"client_names|`client_id`|`client_name`"),
    (r"^docs/", r"stored (key|name|column)"),
    (r"^docs/audit/fixes/workstream-f\.md$", r"."),
    # Other meanings of "client" inside files whose bare words are sensors.
    (r"^apps/server/vibesensor/hotspot/", r"."),
]

# Words that never mean a sensor.
KEEP_WORDS = {
    "TestClient", "testclient", "AsyncClient", "GitHubApiClient", "TestGitHubApiClient",
    "ObdAdminClient", "HTTPClientError", "createWsClient", "WsClient", "WsClientOptions",
    "getBoundingClientRect", "clientWidth", "clientHeight", "clientX", "clientY",
    "client_state", "clients3", "_CLIENT_GONE_EXCEPTIONS", "CLIENT_POWER_ON_WAIT_S",
    "client_connected", "_serve_client", "car_client", "analysis_client", "_recording_client",
    "_speed_source_client", "_health_client", "_preferences_client", "_history_test_client",
    "_clock_client", "_settings_test_client", "_test_client", "car_library_client",
    "_build_client", "update_client", "_update_client", "ws_client", "wsClient", "gpsd_client",
    "test_ws_broadcast_reaches_every_client",
    "test_privileged_helper_units_line_up_with_the_server_and_its_client",
}  # fmt: skip
KEEP_WORD_PARTS = re.compile(
    r"github_api_client|admin_client|http_client|server_client|local_clients"
    r"|fast_clients|gone_clients|helper_client|websocket_client|browser_client"
)

# Words whose replacement is not the plain one.
WORDS = {
    # Each sample's sensor id, as an index into the run's sensor ids
    # (``sensor_of`` is already the (location, name, id) index).
    "client_of": "sensor_id_of",
    "client_of_sensor": "sensor_id_of_sensor",
    "client_codes": "sensor_id_codes",
}

# file pattern -> {word: replacement}; a word mapped to itself stays.
_SENSOR_ID_INDEX = {
    "clients": "sensor_ids",
    "client": "sensor_index",
    "_client": "_sensor_id",
}
FILE_WORDS = [
    (r"^apps/server/vibesensor/analysis/", _SENSOR_ID_INDEX),
    (r"^apps/server/vibesensor/recording/sample_columns\.py$", _SENSOR_ID_INDEX),
    (r"^apps/server/vibesensor/ingest/diagnostics\.py$", {"_client": "_sensor"}),
    # These already call their placed sensors "sensor(s)".
    (
        r"^apps/server/tests/(test_support/sim_pipeline|integration/test_diagnosis_accuracy_benchmark)\.py$",
        {"clients": "devices", "client": "device"},
    ),
    (r"", {"_client": "_client"}),
]

BARE = {"client", "clients", "Client", "Clients", "CLIENT", "CLIENTS"}
S, K = "sensor", "keep"
# file pattern -> (what a bare "client" is, what a bare "clients" is).
BARE_RULES: list[tuple[str, tuple[str, str]]] = []  # filled in below

BARE_RULES += [
    # --- backend ---------------------------------------------------------
    (r"^apps/server/vibesensor/simulator/(server_http|ws_smoke|gps_feed)\.py$", (K, S)),
    (r"^apps/server/vibesensor/simulator/", (S, S)),
    (r"^apps/server/vibesensor/updates/firmware/firmware_cache\.py$", (S, S)),
    (r"^apps/server/vibesensor/(updates|speed|common|clock|hotspot|cli)/", (K, K)),
    (
        r"^apps/server/vibesensor/web/(updates|websocket|ws_message_router|middleware|_helpers)\.py$",
        (K, S),
    ),
    (r"^apps/server/vibesensor/web/settings/", (K, K)),
    (r"^apps/server/vibesensor/", (S, S)),
    (r"^apps/server/(root-helpers|scripts|systemd)/", (K, K)),
    # --- backend tests: a bare "client" is nearly always a TestClient -----
    (
        r"^apps/server/tests/(updates|speed|common|clock|root_helpers|hygiene|app)/",
        (K, K),
    ),
    (r"^apps/server/tests/simulator/test_server_http\.py$", (K, S)),
    (r"^apps/server/tests/simulator/", (S, S)),
    (
        r"^apps/server/tests/test_support/(sim_sensors|sim_clients|sim_pipeline|synthetic_samples)\.py$",
        (S, S),
    ),
    (r"^apps/server/tests/web/test_system_health\.py$", (S, S)),
    (r"^apps/server/tests_e2e/", (S, S)),
    (r"^apps/server/tests/test_support/ws_hub\.py$", (K, K)),
    (r"^apps/server/tests/(ingest|recording|analysis|dsp|history)/", (S, S)),
    (r"^apps/server/tests/live/test_(live_broadcaster|ws_hub)", (K, S)),
    (r"^apps/server/tests/live/", (S, S)),
    (
        r"^apps/server/tests/integration/test_(diagnosis_accuracy_benchmark|sensor_failure_e2e_pipeline)",
        (S, S),
    ),
    (
        r"^apps/server/tests/web/test_(local_mutation_safety|captive_portal|request_observability)",
        (K, K),
    ),
    (r"^apps/server/tests", (K, S)),
    # --- UI ----------------------------------------------------------------
    (r"^apps/ui/(src/ws\.ts|tests/ws\.spec\.ts|src/live_transport\.ts)$", (K, S)),
    (r"^apps/ui/tsconfig.*\.json$", (K, K)),
    (
        r"^apps/ui/(src/api/update_validators\.ts|tests/update_api_validation\.spec\.ts)$",
        (K, S),
    ),
    (
        r"^apps/ui/(tests/maintenance_payload_test_support\.ts|src/pages/update/)",
        (K, S),
    ),
    (r"^apps/ui/", (S, S)),
    # --- firmware, tools ----------------------------------------------------
    (r"^firmware/", (S, S)),
    (r"^tools/", (S, S)),
    # --- docs: reviewed line by line, see KEEP_LINES ------------------------
    (
        r"^(docs/|README\.md$|apps/server/README\.md$|apps/ui/README\.md$|firmware/esp/README\.md$)",
        (S, S),
    ),
    (r"^\.github/instructions/backend\.instructions\.md$", (S, S)),
    (r"^Makefile$", (K, S)),
    (
        r"^(\.github/|SECURITY\.md$|CONTRIBUTING\.md$|\.dockerignore$|\.gitignore$)",
        (K, K),
    ),
    (r"^apps/server/pyproject\.toml$", (K, K)),
]

WORD_RE = re.compile(r"[A-Za-z0-9_]*(?:client|Client|CLIENT)[A-Za-z0-9_]*")
TEXT_SUFFIXES = {
    ".py", ".ts", ".tsx", ".js", ".mjs", ".json", ".jsonc", ".md", ".cpp", ".h", ".c", ".ini",
    ".sh", ".yaml", ".yml", ".toml", ".css", ".html", ".service", ".socket", ".timer",
    ".template", ".conf", ".rules", ".txt", ".cfg", "",
}  # fmt: skip


def _plain(word: str) -> str:
    return (
        word.replace("client", "sensor")
        .replace("Client", "Sensor")
        .replace("CLIENT", "SENSOR")
    )


def _first(rules: list[tuple[str, object]], path: str) -> object | None:
    for pattern, value in rules:
        if re.search(pattern, path):
            return value
    return None


class _File:
    def __init__(self, path: str) -> None:
        self.path = path
        self.keep_lines = [
            re.compile(line) for pattern, line in KEEP_LINES if re.search(pattern, path)
        ]
        self.file_words: dict[str, str] = {}
        for pattern, words in reversed(FILE_WORDS):
            if re.search(pattern, path):
                self.file_words.update(words)
        self.bare = _first(BARE_RULES, path)  # type: ignore[arg-type]
        self.left: list[tuple[int, str, str]] = []

    def _word(self, word: str, line_no: int, line: str) -> str:
        if word in self.file_words:
            return self.file_words[word]
        if word in KEEP_WORDS or KEEP_WORD_PARTS.search(word):
            return word
        if word in WORDS:
            return WORDS[word]
        if word in BARE:
            if self.bare is None:
                self.left.append((line_no, word, line.strip()))
                return word
            singular, plural = self.bare  # type: ignore[misc]
            rule = plural if word.lower().endswith("s") else singular
            return _plain(word) if rule == S else word
        return _plain(word)

    def _rewrite_line(self, line: str, line_no: int) -> str:
        kept = [match.span() for match in KEEP_PHRASES.finditer(line)]

        def word(match: re.Match[str]) -> str:
            if any(start <= match.start() < end for start, end in kept):
                return match.group(0)
            return self._word(match.group(0), line_no, line)

        return WORD_RE.sub(word, line)

    def rewrite(self, text: str) -> str:
        for old, new in PHRASES:
            text = text.replace(old, new)
        for pattern, old, new in FILE_PHRASES:
            if re.search(pattern, self.path):
                text = text.replace(old, new)
        for pattern, replacement in PHRASE_PATTERNS:
            text = re.sub(pattern, replacement, text)
        out = []
        for line_no, line in enumerate(text.split("\n"), start=1):
            if "lient" in line or "LIENT" in line:
                if not any(keep.search(line) for keep in self.keep_lines):
                    line = self._rewrite_line(line, line_no)
            out.append(line)
        return "\n".join(out)


def _tracked() -> list[str]:
    listed = subprocess.run(
        ["git", "ls-files", "-z"], cwd=REPO, check=True, capture_output=True, text=True
    ).stdout
    return [path for path in listed.split("\0") if path]


def _skipped(path: str) -> bool:
    return any(re.search(pattern, path) for pattern in SKIP) or (
        Path(path).suffix not in TEXT_SUFFIXES
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument(
        "--check", action="store_true", help="change nothing; list what is left"
    )
    parser.add_argument(
        "--collisions",
        action="store_true",
        help="with --check: new names a file already uses",
    )
    parser.add_argument(
        "--kept", action="store_true", help="with --check: also list kept words"
    )
    args = parser.parse_args()

    if not args.check:
        for old, new in MOVES.items():
            if (REPO / old).exists():
                (REPO / new).parent.mkdir(parents=True, exist_ok=True)
                subprocess.run(["git", "mv", old, new], cwd=REPO, check=True)
                print(f"moved {old} -> {new}")

    changed = 0
    unreviewed = 0
    for path in _tracked():
        if _skipped(path) or not (REPO / path).is_file():
            continue
        try:
            text = (REPO / path).read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        if "lient" not in text and "LIENT" not in text:
            continue
        rewriter = _File(path)
        new_text = rewriter.rewrite(text)
        for line_no, word, line in rewriter.left:
            unreviewed += 1
            print(f"UNREVIEWED {path}:{line_no}: {word}: {line[:140]}")
        if args.check and args.collisions:
            before = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", text))
            after = {m.group(0) for m in WORD_RE.finditer(text)}
            for word in sorted(after):
                new_word = rewriter._word(word, 0, "")
                if new_word != word and new_word in before:
                    print(f"COLLISION {path}: {word} -> {new_word}")
        if new_text != text:
            changed += 1
            if args.check:
                print(f"WOULD CHANGE {path}")
            else:
                (REPO / path).write_text(new_text, encoding="utf-8")
        if args.check and args.kept:
            for line_no, line in enumerate(new_text.split("\n"), start=1):
                if WORD_RE.search(line):
                    print(f"KEPT {path}:{line_no}: {line.strip()[:160]}")
    left_moves = [old for old in MOVES if (REPO / old).exists()]
    print(
        f"{changed} file(s) {'would change' if args.check else 'changed'}; "
        f"{unreviewed} bare word(s) in files without a rule; {len(left_moves)} file(s) to move"
    )
    return 1 if args.check and (changed or unreviewed or left_moves) else 0


if __name__ == "__main__":
    sys.exit(main())
