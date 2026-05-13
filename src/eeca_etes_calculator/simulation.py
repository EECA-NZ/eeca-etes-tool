"""Simple deterministic ETES storage simulation."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from typing import Sequence

from eeca_etes_calculator.input_contract import DemandProfile, DemandProfileRow

DEFAULT_TIMESTEP_HOURS = 1.0


class SimulationError(ValueError):
    """Raised when a storage simulation cannot be run."""


@dataclass(frozen=True, slots=True)
class EtesStoreConfig:
    """Configuration for a simple ETES store."""

    storage_capacity_kwh: float
    charge_power_kw_e: float
    discharge_power_kw_th: float
    round_trip_efficiency: float
    standing_loss_fraction_per_hour: float
    initial_soc_kwh: float = 0.0


@dataclass(frozen=True, slots=True)
class TimestepEnergy:
    """Energy quantities for one simulation timestep."""

    heat_demand_kwh: float
    electricity_input_kwh: float
    charged_heat_kwh: float
    supplied_heat_kwh: float
    unmet_heat_kwh: float
    standing_loss_kwh: float
    conversion_loss_kwh: float


@dataclass(frozen=True, slots=True)
class SimulationTimestep:
    """One timestep of deterministic ETES simulation output."""

    timestamp: datetime
    duration_hours: float
    energy: TimestepEnergy
    soc_start_kwh: float
    soc_end_kwh: float


@dataclass(frozen=True, slots=True)
class SimulationEnergyTotals:
    """Aggregate energy quantities for a deterministic ETES simulation."""

    heat_demand_kwh: float
    electricity_input_kwh: float
    charged_heat_kwh: float
    supplied_heat_kwh: float
    unmet_heat_kwh: float
    standing_loss_kwh: float
    conversion_loss_kwh: float

    @property
    def total_loss_kwh(self) -> float:
        """Total modelled storage losses."""
        return self.standing_loss_kwh + self.conversion_loss_kwh


@dataclass(frozen=True, slots=True)
class SimulationSummary:
    """High-level deterministic ETES simulation metrics."""

    energy: SimulationEnergyTotals
    timestep_count: int
    initial_soc_kwh: float
    final_soc_kwh: float
    min_soc_kwh: float
    max_soc_kwh: float


@dataclass(frozen=True, slots=True)
class SimulationResult:
    """Complete deterministic ETES simulation result."""

    config: EtesStoreConfig
    heat_stream_ids: tuple[str, ...]
    timesteps: tuple[SimulationTimestep, ...]
    summary: SimulationSummary


def simulate_etes_store(
    profile: DemandProfile,
    config: EtesStoreConfig,
    heat_stream_ids: Sequence[str] | None = None,
    charge_allowed_by_timestep: Sequence[bool] | None = None,
) -> SimulationResult:
    """Simulate a simple ETES store against a clean demand profile."""
    _validate_config(config)
    requested_stream_ids = resolve_heat_stream_ids(profile, heat_stream_ids)
    durations = infer_timestep_durations(profile.rows)
    charge_permissions = _resolve_charge_permissions(
        profile.rows, charge_allowed_by_timestep
    )

    soc_kwh = config.initial_soc_kwh
    timesteps = []
    for row, duration_hours, charge_allowed in zip(
        profile.rows, durations, charge_permissions, strict=True
    ):
        timestep = _simulate_timestep(
            row,
            requested_stream_ids,
            config,
            _TimestepDispatch(
                duration_hours=duration_hours,
                soc_start_kwh=soc_kwh,
                charge_allowed=charge_allowed,
            ),
        )
        timesteps.append(timestep)
        soc_kwh = timestep.soc_end_kwh

    return SimulationResult(
        config=config,
        heat_stream_ids=requested_stream_ids,
        timesteps=tuple(timesteps),
        summary=_summarise_timesteps(tuple(timesteps), config.initial_soc_kwh),
    )


@dataclass(frozen=True, slots=True)
class _TimestepDispatch:
    duration_hours: float
    soc_start_kwh: float
    charge_allowed: bool


def _simulate_timestep(
    row: DemandProfileRow,
    heat_stream_ids: Sequence[str],
    config: EtesStoreConfig,
    dispatch: _TimestepDispatch,
) -> SimulationTimestep:
    standing_loss_kwh = _calculate_standing_loss(
        dispatch.soc_start_kwh,
        config.standing_loss_fraction_per_hour,
        dispatch.duration_hours,
    )
    soc_after_loss_kwh = dispatch.soc_start_kwh - standing_loss_kwh
    charge_result = _calculate_charge(
        config,
        dispatch.duration_hours,
        soc_after_loss_kwh,
        dispatch.charge_allowed,
    )
    heat_demand_kwh = _calculate_heat_demand(
        row, heat_stream_ids, dispatch.duration_hours
    )
    supplied_heat_kwh = min(
        heat_demand_kwh,
        config.discharge_power_kw_th * dispatch.duration_hours,
        soc_after_loss_kwh + charge_result.charged_heat_kwh,
    )

    return SimulationTimestep(
        timestamp=row.timestamp,
        duration_hours=dispatch.duration_hours,
        energy=TimestepEnergy(
            heat_demand_kwh=heat_demand_kwh,
            electricity_input_kwh=charge_result.electricity_input_kwh,
            charged_heat_kwh=charge_result.charged_heat_kwh,
            supplied_heat_kwh=supplied_heat_kwh,
            unmet_heat_kwh=heat_demand_kwh - supplied_heat_kwh,
            standing_loss_kwh=standing_loss_kwh,
            conversion_loss_kwh=charge_result.conversion_loss_kwh,
        ),
        soc_start_kwh=dispatch.soc_start_kwh,
        soc_end_kwh=(
            soc_after_loss_kwh + charge_result.charged_heat_kwh - supplied_heat_kwh
        ),
    )


@dataclass(frozen=True, slots=True)
class _ChargeResult:
    electricity_input_kwh: float
    charged_heat_kwh: float
    conversion_loss_kwh: float


def _calculate_charge(
    config: EtesStoreConfig,
    duration_hours: float,
    current_soc_kwh: float,
    charge_allowed: bool,
) -> _ChargeResult:
    if not charge_allowed:
        return _ChargeResult(
            electricity_input_kwh=0.0,
            charged_heat_kwh=0.0,
            conversion_loss_kwh=0.0,
        )

    available_electricity_kwh = config.charge_power_kw_e * duration_hours
    storage_room_kwh = config.storage_capacity_kwh - current_soc_kwh
    capacity_limited_electricity_kwh = storage_room_kwh / config.round_trip_efficiency
    electricity_input_kwh = min(
        available_electricity_kwh, capacity_limited_electricity_kwh
    )
    charged_heat_kwh = electricity_input_kwh * config.round_trip_efficiency
    return _ChargeResult(
        electricity_input_kwh=electricity_input_kwh,
        charged_heat_kwh=charged_heat_kwh,
        conversion_loss_kwh=electricity_input_kwh - charged_heat_kwh,
    )


def _calculate_standing_loss(
    soc_kwh: float, standing_loss_fraction_per_hour: float, duration_hours: float
) -> float:
    retained_fraction = (1.0 - standing_loss_fraction_per_hour) ** duration_hours
    return soc_kwh * (1.0 - retained_fraction)


def _calculate_heat_demand(
    row: DemandProfileRow, heat_stream_ids: Sequence[str], duration_hours: float
) -> float:
    heat_demand_kw = sum(
        row.heat_kw_by_stream[stream_id] for stream_id in heat_stream_ids
    )
    return heat_demand_kw * duration_hours


def _summarise_timesteps(
    timesteps: tuple[SimulationTimestep, ...], initial_soc_kwh: float
) -> SimulationSummary:
    totals = SimulationEnergyTotals(
        heat_demand_kwh=sum(item.energy.heat_demand_kwh for item in timesteps),
        electricity_input_kwh=sum(
            item.energy.electricity_input_kwh for item in timesteps
        ),
        charged_heat_kwh=sum(item.energy.charged_heat_kwh for item in timesteps),
        supplied_heat_kwh=sum(item.energy.supplied_heat_kwh for item in timesteps),
        unmet_heat_kwh=sum(item.energy.unmet_heat_kwh for item in timesteps),
        standing_loss_kwh=sum(item.energy.standing_loss_kwh for item in timesteps),
        conversion_loss_kwh=sum(item.energy.conversion_loss_kwh for item in timesteps),
    )
    soc_values = (initial_soc_kwh,) + tuple(
        timestep.soc_end_kwh for timestep in timesteps
    )
    return SimulationSummary(
        energy=totals,
        timestep_count=len(timesteps),
        initial_soc_kwh=initial_soc_kwh,
        final_soc_kwh=soc_values[-1],
        min_soc_kwh=min(soc_values),
        max_soc_kwh=max(soc_values),
    )


def resolve_heat_stream_ids(
    profile: DemandProfile, heat_stream_ids: Sequence[str] | None
) -> tuple[str, ...]:
    """Resolve requested heat stream IDs against a demand profile."""
    profile_stream_ids = tuple(
        heat_stream.stream_id for heat_stream in profile.heat_streams
    )
    if heat_stream_ids is None:
        return profile_stream_ids

    missing_stream_ids = sorted(set(heat_stream_ids) - set(profile_stream_ids))
    if missing_stream_ids:
        raise SimulationError(
            f"Unknown heat stream IDs: {', '.join(missing_stream_ids)}."
        )
    return tuple(heat_stream_ids)


def infer_timestep_durations(rows: Sequence[DemandProfileRow]) -> tuple[float, ...]:
    """Infer wall-clock timestep durations from demand profile rows."""
    if not rows:
        raise SimulationError("Demand profile must contain at least one row.")
    if len(rows) == 1:
        return (DEFAULT_TIMESTEP_HOURS,)

    durations = [
        _duration_hours(current_row.timestamp, next_row.timestamp)
        for current_row, next_row in zip(rows[:-1], rows[1:])
    ]
    return tuple(durations + [durations[-1]])


def _resolve_charge_permissions(
    rows: Sequence[DemandProfileRow],
    charge_allowed_by_timestep: Sequence[bool] | None,
) -> tuple[bool, ...]:
    if charge_allowed_by_timestep is None:
        return tuple(True for _ in rows)

    if len(charge_allowed_by_timestep) != len(rows):
        raise SimulationError(
            "charge_allowed_by_timestep must have one value per demand profile row."
        )
    if not all(isinstance(item, bool) for item in charge_allowed_by_timestep):
        raise SimulationError("charge_allowed_by_timestep values must be booleans.")
    return tuple(charge_allowed_by_timestep)


def _duration_hours(current_timestamp: datetime, next_timestamp: datetime) -> float:
    duration_hours = (
        next_timestamp.replace(tzinfo=None) - current_timestamp.replace(tzinfo=None)
    ).total_seconds() / 3600.0
    if duration_hours <= 0:
        raise SimulationError("Demand profile timestamps must be strictly increasing.")
    return duration_hours


def _validate_config(config: EtesStoreConfig) -> None:
    _validate_positive(config.storage_capacity_kwh, "storage_capacity_kwh")
    _validate_non_negative(config.charge_power_kw_e, "charge_power_kw_e")
    _validate_non_negative(config.discharge_power_kw_th, "discharge_power_kw_th")
    _validate_non_negative(config.initial_soc_kwh, "initial_soc_kwh")
    if config.initial_soc_kwh > config.storage_capacity_kwh:
        raise SimulationError("initial_soc_kwh cannot exceed storage_capacity_kwh.")
    if not 0 < config.round_trip_efficiency <= 1:
        raise SimulationError(
            "round_trip_efficiency must be greater than 0 and at most 1."
        )
    if not 0 <= config.standing_loss_fraction_per_hour < 1:
        raise SimulationError(
            "standing_loss_fraction_per_hour must be at least 0 and less than 1."
        )


def _validate_positive(value: float, field_name: str) -> None:
    if not math.isfinite(value) or value <= 0:
        raise SimulationError(f"{field_name} must be finite and greater than 0.")


def _validate_non_negative(value: float, field_name: str) -> None:
    if not math.isfinite(value) or value < 0:
        raise SimulationError(f"{field_name} must be finite and non-negative.")
