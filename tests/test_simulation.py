"""Tests for deterministic ETES storage simulation."""

from io import StringIO
from pathlib import Path

import pytest

from eeca_etes_calculator.input_contract import read_demand_profile_csv
from eeca_etes_calculator.simulation import (
    EtesStoreConfig,
    SimulationError,
    simulate_etes_store,
)

SAMPLE_PROFILE_CSV = (
    Path(__file__).resolve().parents[1]
    / "sample_data"
    / "generic_dairy_heat_demand_profile.csv"
)


def test_simulate_etes_store_tracks_charge_discharge_and_losses():
    """A tiny profile should produce transparent deterministic energy flows."""
    profile = _read_profile(
        "timestamp,heat_kw:steam:medium=steam:temp_c=220\n"
        "2026-01-01T00:00:00+13:00,5\n"
        "2026-01-01T01:00:00+13:00,5\n"
    )
    config = EtesStoreConfig(
        storage_capacity_kwh=10,
        charge_power_kw_e=10,
        discharge_power_kw_th=5,
        round_trip_efficiency=0.8,
        standing_loss_fraction_per_hour=0,
    )

    result = simulate_etes_store(profile, config)

    assert result.heat_stream_ids == ("steam",)
    assert result.timesteps[0].energy.electricity_input_kwh == 10
    assert result.timesteps[0].energy.charged_heat_kwh == 8
    assert result.timesteps[0].energy.supplied_heat_kwh == 5
    assert result.timesteps[0].soc_end_kwh == 3
    assert result.timesteps[1].energy.electricity_input_kwh == pytest.approx(8.75)
    assert result.timesteps[1].soc_end_kwh == 5
    assert result.summary.energy.heat_demand_kwh == 10
    assert result.summary.energy.supplied_heat_kwh == 10
    assert result.summary.energy.unmet_heat_kwh == 0
    assert result.summary.energy.conversion_loss_kwh == pytest.approx(3.75)
    assert result.summary.final_soc_kwh == 5


def test_simulate_etes_store_applies_standing_loss():
    """Standing losses should reduce state of charge before dispatch."""
    profile = _read_profile(
        "timestamp,heat_kw:steam:medium=steam:temp_c=220\n"
        "2026-01-01T00:00:00+13:00,0\n"
    )
    config = EtesStoreConfig(
        storage_capacity_kwh=100,
        charge_power_kw_e=0,
        discharge_power_kw_th=0,
        round_trip_efficiency=1,
        standing_loss_fraction_per_hour=0.1,
        initial_soc_kwh=100,
    )

    result = simulate_etes_store(profile, config)

    assert result.timesteps[0].energy.standing_loss_kwh == pytest.approx(10)
    assert result.timesteps[0].soc_end_kwh == pytest.approx(90)
    assert result.summary.energy.total_loss_kwh == pytest.approx(10)


def test_simulate_etes_store_can_block_charging_by_timestep():
    """Dispatch policy inputs should be able to block charging on selected rows."""
    profile = _read_profile(
        "timestamp,heat_kw:steam:medium=steam:temp_c=220\n"
        "2026-01-01T00:00:00+13:00,0\n"
        "2026-01-01T01:00:00+13:00,8\n"
    )
    config = EtesStoreConfig(
        storage_capacity_kwh=16,
        charge_power_kw_e=12,
        discharge_power_kw_th=8,
        round_trip_efficiency=0.75,
        standing_loss_fraction_per_hour=0,
    )

    result = simulate_etes_store(
        profile,
        config,
        charge_allowed_by_timestep=(True, False),
    )

    assert result.timesteps[0].energy.electricity_input_kwh == 12
    assert result.timesteps[0].soc_end_kwh == 9
    assert result.timesteps[1].energy.electricity_input_kwh == 0
    assert result.timesteps[1].energy.supplied_heat_kwh == 8
    assert result.timesteps[1].soc_end_kwh == 1


def test_simulate_etes_store_can_target_one_heat_stream():
    """The simulator should be able to run against a subset of streams."""
    profile = _read_profile(
        "timestamp,"
        "heat_kw:steam:medium=steam:temp_c=220,"
        "heat_kw:hot_water:medium=hot_water:temp_c=80\n"
        "2026-01-01T00:00:00+13:00,8,2\n"
    )
    config = EtesStoreConfig(
        storage_capacity_kwh=20,
        charge_power_kw_e=20,
        discharge_power_kw_th=20,
        round_trip_efficiency=1,
        standing_loss_fraction_per_hour=0,
    )

    result = simulate_etes_store(profile, config, heat_stream_ids=("steam",))

    assert result.summary.energy.heat_demand_kwh == 8
    assert result.summary.energy.supplied_heat_kwh == 8


def test_simulate_etes_store_uses_wall_clock_durations_across_dst():
    """DST offset changes should not create zero-hour process intervals."""
    profile = _read_profile(
        "timestamp,heat_kw:steam:medium=steam:temp_c=220\n"
        "2026-09-27T02:00:00+12:00,10\n"
        "2026-09-27T03:00:00+13:00,10\n"
    )
    config = EtesStoreConfig(
        storage_capacity_kwh=20,
        charge_power_kw_e=20,
        discharge_power_kw_th=20,
        round_trip_efficiency=1,
        standing_loss_fraction_per_hour=0,
    )

    result = simulate_etes_store(profile, config)

    assert result.timesteps[0].duration_hours == 1
    assert result.summary.energy.heat_demand_kwh == 20


def test_simulate_etes_store_rejects_unknown_heat_stream():
    """Requested stream IDs should exist in the demand profile."""
    profile = _read_profile(
        "timestamp,heat_kw:steam:medium=steam:temp_c=220\n"
        "2026-01-01T00:00:00+13:00,5\n"
    )
    config = EtesStoreConfig(
        storage_capacity_kwh=10,
        charge_power_kw_e=10,
        discharge_power_kw_th=10,
        round_trip_efficiency=1,
        standing_loss_fraction_per_hour=0,
    )

    with pytest.raises(SimulationError, match="hot_water"):
        simulate_etes_store(profile, config, heat_stream_ids=("hot_water",))


def test_simulate_etes_store_runs_full_dairy_sample():
    """The committed dairy sample should run through the demo simulation."""
    with SAMPLE_PROFILE_CSV.open(encoding="utf-8") as csv_file:
        profile = read_demand_profile_csv(csv_file)
    config = EtesStoreConfig(
        storage_capacity_kwh=250_000,
        charge_power_kw_e=120_000,
        discharge_power_kw_th=120_000,
        round_trip_efficiency=0.85,
        standing_loss_fraction_per_hour=0.0005,
    )

    result = simulate_etes_store(profile, config)

    assert result.summary.timestep_count == 8760
    assert result.summary.energy.heat_demand_kwh == pytest.approx(
        sum(row.heat_kw_total for row in profile.rows)
    )
    assert result.summary.energy.supplied_heat_kwh > 0
    assert result.summary.energy.unmet_heat_kwh < result.summary.energy.heat_demand_kwh
    assert 0 <= result.summary.final_soc_kwh <= config.storage_capacity_kwh
    assert result.summary.max_soc_kwh <= config.storage_capacity_kwh


def _read_profile(csv_text: str):
    return read_demand_profile_csv(StringIO(csv_text))
