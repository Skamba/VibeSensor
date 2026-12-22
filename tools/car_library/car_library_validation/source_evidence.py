"""Checks that the evidence a vehicle row cites exists in the bundled source packs."""

from __future__ import annotations

import json
from collections.abc import Iterator, Sequence
from pathlib import Path

from car_library_validation._rules import CarLibraryValidationIssue
from vibesensor.domain.vehicle_configuration import VehicleConfiguration

_SOURCE_PACKS_DIR = Path(__file__).resolve().parent / "data" / "car_sources"
_SOURCE_FIELDS = ("id", "url", "title", "note", "confidence")


def load_source_ids(source_packs_dir: Path = _SOURCE_PACKS_DIR) -> frozenset[str]:
    """The ids of every source document; a malformed pack raises ``ValueError``."""

    ids: set[str] = set()
    for path in sorted(source_packs_dir.glob("*.json")):
        pack = json.loads(path.read_text(encoding="utf-8"))
        for source in pack["sources"]:
            for field in _SOURCE_FIELDS:
                if not str(source.get(field) or "").strip():
                    raise ValueError(f"{path}: {source} has no {field!r}")
            source_id = source["id"]
            if not source_id.startswith(f"{pack['pack_id']}:"):
                raise ValueError(
                    f"{path}: {source_id!r} must start with {pack['pack_id']!r}:"
                )
            if source_id in ids:
                raise ValueError(f"{path} duplicates source id {source_id!r}")
            ids.add(source_id)
    if not ids:
        raise ValueError(f"No car source packs in {source_packs_dir}")
    return frozenset(ids)


def validate_source_evidence(
    configs: Sequence[VehicleConfiguration],
) -> tuple[CarLibraryValidationIssue, ...]:
    """Every missing or unknown evidence reference in *configs*."""

    source_ids = load_source_ids()
    return tuple(
        issue for config in configs for issue in _validate_row(config, source_ids)
    )


def _validate_row(
    config: VehicleConfiguration, source_ids: frozenset[str]
) -> Iterator[CarLibraryValidationIssue]:
    entity = f"{config.brand}|{config.model_name}|{config.variant_name}"
    label = f"{config.brand} {config.model_name} / {config.variant_name}"

    metadata = {
        f"field {field!r}": config.metadata_for(field)
        for field in config.coverage_policy_fields
    }
    metadata["field 'gear_ratios'"] = config.gear_ratios_metadata
    for option in config.tire_options:
        metadata[f"tire option {option.name!r}"] = option.metadata

    refs = [
        (where, ref)
        for where, entry in metadata.items()
        if entry is not None
        for ref in entry.evidence_refs
    ]
    refs += [
        ("verification note", ref)
        for note in config.verification_notes
        for ref in note.evidence_refs
    ]
    refs += [
        ("unresolved item", ref)
        for item in config.unresolved
        for ref in item.evidence_refs
    ]

    for where, entry in metadata.items():
        if (
            entry is not None
            and entry.requires_evidence_refs
            and not entry.evidence_refs
        ):
            yield CarLibraryValidationIssue(
                "missing_required_evidence_refs",
                entity,
                f"{label} {where} uses confidence {entry.confidence!r} but has no evidence_refs",
            )
    for where, ref in refs:
        if ref not in source_ids:
            yield CarLibraryValidationIssue(
                "missing_source_reference",
                entity,
                f"{label} {where} references unknown source {ref!r}",
            )
