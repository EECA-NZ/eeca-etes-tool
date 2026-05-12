"""Tests for the clean demand profile input contract."""

from io import StringIO
from pathlib import Path

import pytest

from eeca_etes_calculator.input_contract import (
    HEAT_KW_TOTAL_COLUMN,
    SITE_ELECTRICITY_KW_COLUMN,
    TIMESTAMP_COLUMN,
    InputContractError,
    parse_demand_profile_row,
    parse_heat_stream_column,
    read_demand_profile_csv,
    validate_columns,
)

STEAM_COLUMN = "heat_kw:steam:medium=steam:temp_c=220"
STEAM_WITH_PRESSURE_COLUMN = "heat_kw:steam:medium=steam:temp_c=220:pressure_bar_g=10"
HOT_WATER_COLUMN = "heat_kw:hot_water:medium=hot_water:temp_c=80"
SAMPLE_PROFILE_CSV = (
    Path(__file__).resolve().parents[1]
    / "sample_data"
    / "generic_dairy_heat_demand_profile.csv"
)


def test_read_demand_profile_csv_parses_valid_stream_rows():
    """A valid clean profile should parse streams and demand rows."""
    csv_file = StringIO(
        "timestamp,heat_kw_total,"
        f"{STEAM_WITH_PRESSURE_COLUMN},{HOT_WATER_COLUMN},site_electricity_kw\n"
        "2026-01-01T00:00:00+13:00,1000,700,300,450\n"
        "2026-01-01T00:30:00+13:00,800,500,300,\n"
    )

    profile = read_demand_profile_csv(csv_file)

    assert len(profile.heat_streams) == 2
    assert profile.heat_streams[0].stream_id == "steam"
    assert profile.heat_streams[0].medium == "steam"
    assert profile.heat_streams[0].temperature_c == 220.0
    assert profile.heat_streams[0].pressure_bar_g == 10.0
    assert profile.heat_streams[1].stream_id == "hot_water"
    assert len(profile.rows) == 2
    assert profile.rows[0].timestamp.isoformat() == "2026-01-01T00:00:00+13:00"
    assert profile.rows[0].heat_kw_total == 1000.0
    assert profile.rows[0].heat_kw_by_stream["steam"] == 700.0
    assert profile.rows[0].heat_kw_by_stream["hot_water"] == 300.0
    assert profile.rows[0].site_electricity_kw == 450.0
    assert profile.rows[1].site_electricity_kw is None


def test_sample_dairy_profile_csv_matches_input_contract():
    """The curated dairy sample should parse through the public contract."""
    with SAMPLE_PROFILE_CSV.open(encoding="utf-8") as csv_file:
        profile = read_demand_profile_csv(csv_file)

    assert len(profile.heat_streams) == 2
    assert profile.heat_streams[0].stream_id == "steam"
    assert profile.heat_streams[0].medium == "steam"
    assert profile.heat_streams[0].temperature_c == 220.0
    assert profile.heat_streams[1].stream_id == "hot_water"
    assert profile.heat_streams[1].medium == "hot_water"
    assert profile.heat_streams[1].temperature_c == 80.0

    assert len(profile.rows) == 8760
    assert profile.rows[0].timestamp.isoformat() == "2026-01-01T00:00:00+13:00"
    assert profile.rows[0].heat_kw_total == 76609.0
    assert profile.rows[0].heat_kw_by_stream == {
        "steam": 69714.0,
        "hot_water": 6895.0,
    }
    assert profile.rows[-1].timestamp.isoformat() == "2026-12-31T23:00:00+13:00"
    assert profile.rows[-1].heat_kw_total == 90944.0

    interpolated_row = next(
        row
        for row in profile.rows
        if row.timestamp.isoformat() == "2026-07-04T10:00:00+12:00"
    )
    assert interpolated_row.heat_kw_total == pytest.approx(152.666667)


def test_parse_heat_stream_column_accepts_stream_without_pressure():
    """Pressure metadata should be optional for stream columns."""
    heat_stream = parse_heat_stream_column(STEAM_COLUMN)

    assert heat_stream.stream_id == "steam"
    assert heat_stream.medium == "steam"
    assert heat_stream.temperature_c == 220.0
    assert heat_stream.pressure_bar_g is None


def test_validate_columns_rejects_missing_timestamp():
    """The timestamp column should be required before row parsing."""
    fieldnames = [HEAT_KW_TOTAL_COLUMN, STEAM_COLUMN]

    with pytest.raises(InputContractError, match=TIMESTAMP_COLUMN):
        validate_columns(fieldnames)


def test_validate_columns_rejects_missing_heat_stream_columns():
    """At least one stream-specific heat demand column should be required."""
    fieldnames = [TIMESTAMP_COLUMN, HEAT_KW_TOTAL_COLUMN]

    with pytest.raises(InputContractError, match="at least one"):
        validate_columns(fieldnames)


def test_validate_columns_rejects_unexpected_columns():
    """Unexpected columns should be rejected for the clean contract."""
    fieldnames = [
        TIMESTAMP_COLUMN,
        HEAT_KW_TOTAL_COLUMN,
        STEAM_COLUMN,
        SITE_ELECTRICITY_KW_COLUMN,
        "steam_pressure_bar",
    ]

    with pytest.raises(InputContractError, match="steam_pressure_bar"):
        validate_columns(fieldnames)


def test_validate_columns_rejects_stream_columns_missing_metadata():
    """Stream columns should include all required metadata fields."""
    fieldnames = [TIMESTAMP_COLUMN, "heat_kw:steam:medium=steam"]

    with pytest.raises(InputContractError, match="temp_c"):
        validate_columns(fieldnames)


def test_validate_columns_rejects_duplicate_stream_ids():
    """Stream IDs should be unique even if their metadata differs."""
    fieldnames = [
        TIMESTAMP_COLUMN,
        "heat_kw:steam:medium=steam:temp_c=220",
        "heat_kw:steam:medium=steam:temp_c=221",
    ]

    with pytest.raises(InputContractError, match="duplicate stream IDs"):
        validate_columns(fieldnames)


def test_parse_demand_profile_row_computes_total_when_not_declared():
    """The row total should be computed when no total column is supplied."""
    heat_streams = validate_columns([TIMESTAMP_COLUMN, STEAM_COLUMN, HOT_WATER_COLUMN])
    row = {
        TIMESTAMP_COLUMN: "2026-01-01T00:00:00+13:00",
        STEAM_COLUMN: "80",
        HOT_WATER_COLUMN: "20",
    }

    parsed_row = parse_demand_profile_row(row, heat_streams)

    assert parsed_row.heat_kw_total == 100.0


def test_parse_demand_profile_row_rejects_timestamp_without_offset():
    """Timestamps must include a UTC offset to make DST handling explicit."""
    heat_streams = validate_columns([TIMESTAMP_COLUMN, STEAM_COLUMN])
    row = {
        TIMESTAMP_COLUMN: "2026-01-01T00:00:00",
        STEAM_COLUMN: "100",
    }

    with pytest.raises(InputContractError, match="UTC offset"):
        parse_demand_profile_row(row, heat_streams)


def test_parse_demand_profile_row_rejects_negative_demands():
    """Demand values should be finite and non-negative."""
    heat_streams = validate_columns([TIMESTAMP_COLUMN, STEAM_COLUMN])
    row = {
        TIMESTAMP_COLUMN: "2026-01-01T00:00:00+13:00",
        STEAM_COLUMN: "-80",
    }

    with pytest.raises(InputContractError, match="non-negative"):
        parse_demand_profile_row(row, heat_streams)


def test_parse_demand_profile_row_rejects_unbalanced_declared_total():
    """A declared total should equal the sum of stream heat demands."""
    heat_streams = validate_columns(
        [TIMESTAMP_COLUMN, HEAT_KW_TOTAL_COLUMN, STEAM_COLUMN, HOT_WATER_COLUMN]
    )
    row = {
        TIMESTAMP_COLUMN: "2026-01-01T00:00:00+13:00",
        HEAT_KW_TOTAL_COLUMN: "100",
        STEAM_COLUMN: "80",
        HOT_WATER_COLUMN: "30",
    }

    with pytest.raises(InputContractError, match=HEAT_KW_TOTAL_COLUMN):
        parse_demand_profile_row(row, heat_streams)
