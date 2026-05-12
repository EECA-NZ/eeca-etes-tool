"""Canonical clean input contract for ETES screening calculations."""

from __future__ import annotations

import csv
import math
import re
from dataclasses import dataclass
from datetime import datetime
from types import MappingProxyType
from typing import Mapping, Sequence, TextIO

TIMESTAMP_COLUMN = "timestamp"
HEAT_KW_TOTAL_COLUMN = "heat_kw_total"
SITE_ELECTRICITY_KW_COLUMN = "site_electricity_kw"

HEAT_STREAM_COLUMN_PREFIX = "heat_kw:"
STREAM_COLUMN_SEPARATOR = ":"
STREAM_METADATA_SEPARATOR = "="

REQUIRED_FIXED_COLUMNS = (TIMESTAMP_COLUMN,)
OPTIONAL_FIXED_COLUMNS = (HEAT_KW_TOTAL_COLUMN, SITE_ELECTRICITY_KW_COLUMN)
ALLOWED_STREAM_METADATA_KEYS = frozenset({"medium", "temp_c", "pressure_bar_g"})
REQUIRED_STREAM_METADATA_KEYS = frozenset({"medium", "temp_c"})
HEAT_BALANCE_ABSOLUTE_TOLERANCE_KW = 1e-6
STREAM_TOKEN_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


class InputContractError(ValueError):
    """Raised when a clean input profile does not match the input contract."""


@dataclass(frozen=True, slots=True)
class HeatStreamDefinition:
    """Metadata encoded in one heat-demand column name."""

    column_name: str
    stream_id: str
    medium: str
    temperature_c: float
    pressure_bar_g: float | None = None


@dataclass(frozen=True, slots=True)
class DemandProfileRow:
    """One canonical timestep from a clean process heat demand profile."""

    timestamp: datetime
    heat_kw_by_stream: Mapping[str, float]
    heat_kw_total: float
    site_electricity_kw: float | None = None


@dataclass(frozen=True, slots=True)
class DemandProfile:
    """A validated clean process heat demand profile."""

    heat_streams: tuple[HeatStreamDefinition, ...]
    rows: tuple[DemandProfileRow, ...]


def validate_columns(
    fieldnames: Sequence[str] | None,
) -> tuple[HeatStreamDefinition, ...]:
    """Validate clean CSV column names and return declared heat streams."""
    if fieldnames is None:
        raise InputContractError("CSV input must include a header row.")

    duplicate_columns = sorted(
        {fieldname for fieldname in fieldnames if fieldnames.count(fieldname) > 1}
    )
    missing_columns = [
        column for column in REQUIRED_FIXED_COLUMNS if column not in fieldnames
    ]

    errors = []
    if duplicate_columns:
        errors.append(f"duplicate columns: {', '.join(duplicate_columns)}")
    if missing_columns:
        errors.append(f"missing columns: {', '.join(missing_columns)}")

    heat_streams = []
    unexpected_columns = []
    allowed_fixed_columns = set(REQUIRED_FIXED_COLUMNS + OPTIONAL_FIXED_COLUMNS)
    for fieldname in fieldnames:
        if fieldname in allowed_fixed_columns:
            continue
        if fieldname.startswith(HEAT_STREAM_COLUMN_PREFIX):
            try:
                heat_streams.append(parse_heat_stream_column(fieldname))
            except InputContractError as exc:
                errors.append(str(exc))
            continue
        unexpected_columns.append(fieldname)

    if unexpected_columns:
        errors.append(f"unexpected columns: {', '.join(unexpected_columns)}")
    if not heat_streams:
        errors.append(
            f"at least one {HEAT_STREAM_COLUMN_PREFIX}<stream_id> column is required"
        )

    duplicate_stream_ids = sorted(
        {
            heat_stream.stream_id
            for heat_stream in heat_streams
            if _count_stream_id(heat_stream.stream_id, heat_streams) > 1
        }
    )
    if duplicate_stream_ids:
        errors.append(f"duplicate stream IDs: {', '.join(duplicate_stream_ids)}")

    if errors:
        raise InputContractError("; ".join(errors))

    return tuple(heat_streams)


def parse_heat_stream_column(column_name: str) -> HeatStreamDefinition:
    """Parse one heat stream column name into structured metadata."""
    if not column_name.startswith(HEAT_STREAM_COLUMN_PREFIX):
        raise InputContractError(
            f"{column_name} must start with {HEAT_STREAM_COLUMN_PREFIX}."
        )

    stream_parts = column_name.removeprefix(HEAT_STREAM_COLUMN_PREFIX).split(
        STREAM_COLUMN_SEPARATOR
    )
    stream_id = stream_parts[0]
    if not _is_valid_token(stream_id):
        raise InputContractError(f"{column_name} has an invalid stream ID.")

    metadata = _parse_stream_metadata(column_name, stream_parts[1:])
    missing_keys = REQUIRED_STREAM_METADATA_KEYS - metadata.keys()
    if missing_keys:
        raise InputContractError(
            f"{column_name} is missing metadata: {', '.join(sorted(missing_keys))}."
        )

    return HeatStreamDefinition(
        column_name=column_name,
        stream_id=stream_id,
        medium=metadata["medium"],
        temperature_c=_parse_finite_float(metadata["temp_c"], "temp_c"),
        pressure_bar_g=_parse_optional_pressure_bar_g(metadata.get("pressure_bar_g")),
    )


def read_demand_profile_csv(csv_file: TextIO) -> DemandProfile:
    """Read a clean CSV profile into a canonical demand profile."""
    reader = csv.DictReader(csv_file)
    heat_streams = validate_columns(reader.fieldnames)
    rows = tuple(
        parse_demand_profile_row(row, heat_streams, line_number=line_number)
        for line_number, row in enumerate(reader, start=2)
    )
    return DemandProfile(heat_streams=heat_streams, rows=rows)


def parse_demand_profile_row(
    row: Mapping[str, str | None],
    heat_streams: Sequence[HeatStreamDefinition],
    line_number: int | None = None,
) -> DemandProfileRow:
    """Parse and validate one clean CSV row."""
    heat_kw_by_stream = {
        heat_stream.stream_id: _parse_non_negative_float(
            _require_value(row, heat_stream.column_name, line_number),
            heat_stream.column_name,
            line_number,
        )
        for heat_stream in heat_streams
    }
    computed_heat_kw_total = sum(heat_kw_by_stream.values())
    declared_heat_kw_total = _parse_optional_non_negative_float(
        row.get(HEAT_KW_TOTAL_COLUMN), HEAT_KW_TOTAL_COLUMN, line_number
    )

    if declared_heat_kw_total is not None:
        _validate_heat_balance(
            declared_heat_kw_total, computed_heat_kw_total, line_number
        )

    return DemandProfileRow(
        timestamp=_parse_timestamp(
            _require_value(row, TIMESTAMP_COLUMN, line_number), line_number
        ),
        heat_kw_by_stream=MappingProxyType(heat_kw_by_stream),
        heat_kw_total=(
            declared_heat_kw_total
            if declared_heat_kw_total is not None
            else computed_heat_kw_total
        ),
        site_electricity_kw=_parse_optional_non_negative_float(
            row.get(SITE_ELECTRICITY_KW_COLUMN),
            SITE_ELECTRICITY_KW_COLUMN,
            line_number,
        ),
    )


def _parse_stream_metadata(
    column_name: str, metadata_parts: Sequence[str]
) -> dict[str, str]:
    metadata = {}
    for metadata_part in metadata_parts:
        key, separator, value = metadata_part.partition(STREAM_METADATA_SEPARATOR)
        if not separator or not key or not value:
            raise InputContractError(
                f"{column_name} has invalid metadata segment {metadata_part}."
            )
        if key not in ALLOWED_STREAM_METADATA_KEYS:
            raise InputContractError(
                f"{column_name} has unsupported metadata key {key}."
            )
        if key in metadata:
            raise InputContractError(f"{column_name} repeats metadata key {key}.")
        if key == "medium" and not _is_valid_token(value):
            raise InputContractError(f"{column_name} has an invalid medium.")
        metadata[key] = value
    return metadata


def _parse_timestamp(value: str, line_number: int | None) -> datetime:
    try:
        timestamp = datetime.fromisoformat(value)
    except ValueError as exc:
        raise InputContractError(
            f"{_line_prefix(line_number)}{TIMESTAMP_COLUMN} must be ISO 8601."
        ) from exc

    if timestamp.utcoffset() is None:
        raise InputContractError(
            f"{_line_prefix(line_number)}{TIMESTAMP_COLUMN} must include a UTC offset."
        )

    return timestamp


def _parse_optional_non_negative_float(
    value: str | None, column: str, line_number: int | None
) -> float | None:
    if value is None or not value.strip():
        return None
    return _parse_non_negative_float(value, column, line_number)


def _parse_non_negative_float(
    value: str, column: str, line_number: int | None
) -> float:
    parsed_value = _parse_finite_float(value, column, line_number)
    if parsed_value < 0:
        raise InputContractError(
            f"{_line_prefix(line_number)}{column} must be non-negative."
        )
    return parsed_value


def _parse_optional_pressure_bar_g(value: str | None) -> float | None:
    if value is None:
        return None
    pressure_bar_g = _parse_finite_float(value, "pressure_bar_g")
    if pressure_bar_g < 0:
        raise InputContractError("pressure_bar_g must be non-negative.")
    return pressure_bar_g


def _parse_finite_float(
    value: str, field_name: str, line_number: int | None = None
) -> float:
    try:
        parsed_value = float(value)
    except ValueError as exc:
        raise InputContractError(
            f"{_line_prefix(line_number)}{field_name} must be numeric."
        ) from exc

    if not math.isfinite(parsed_value):
        raise InputContractError(
            f"{_line_prefix(line_number)}{field_name} must be finite."
        )
    return parsed_value


def _require_value(
    row: Mapping[str, str | None], column: str, line_number: int | None
) -> str:
    value = row.get(column)
    if value is None or not value.strip():
        raise InputContractError(f"{_line_prefix(line_number)}{column} is required.")
    return value.strip()


def _validate_heat_balance(
    declared_heat_kw_total: float,
    computed_heat_kw_total: float,
    line_number: int | None,
) -> None:
    if not math.isclose(
        declared_heat_kw_total,
        computed_heat_kw_total,
        rel_tol=0.0,
        abs_tol=HEAT_BALANCE_ABSOLUTE_TOLERANCE_KW,
    ):
        raise InputContractError(
            f"{_line_prefix(line_number)}{HEAT_KW_TOTAL_COLUMN} must equal "
            "the sum of heat stream columns."
        )


def _is_valid_token(value: str) -> bool:
    return bool(STREAM_TOKEN_PATTERN.fullmatch(value))


def _count_stream_id(
    stream_id: str, heat_streams: Sequence[HeatStreamDefinition]
) -> int:
    return sum(1 for heat_stream in heat_streams if heat_stream.stream_id == stream_id)


def _line_prefix(line_number: int | None) -> str:
    if line_number is None:
        return ""
    return f"line {line_number}: "
