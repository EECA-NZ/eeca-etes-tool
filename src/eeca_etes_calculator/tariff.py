"""Time-of-use electricity tariff definitions and calculations."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, time
from typing import Sequence


class TariffError(ValueError):
    """Raised when a tariff cannot be evaluated."""


@dataclass(frozen=True, slots=True)
class TariffRatePeriod:
    """One seasonal time-of-use energy rate period."""

    name: str
    months: tuple[int, ...]
    start_time: time
    end_time: time
    price_nzd_per_kwh: float

    def matches(self, timestamp: datetime) -> bool:
        """Return whether this rate applies to a local timestamp."""
        if timestamp.month not in self.months:
            return False

        timestamp_time = timestamp.timetz().replace(tzinfo=None)
        if self.start_time == self.end_time:
            return True
        if self.start_time < self.end_time:
            return self.start_time <= timestamp_time < self.end_time
        return timestamp_time >= self.start_time or timestamp_time < self.end_time


@dataclass(frozen=True, slots=True)
class EnergyTariff:
    """Import and export energy rates for one tariff."""

    tariff_id: str
    name: str
    import_rates: tuple[TariffRatePeriod, ...]
    export_rates: tuple[TariffRatePeriod, ...]

    def import_rate_at(self, timestamp: datetime) -> TariffRatePeriod:
        """Return the import rate that applies to a timestamp."""
        return _single_matching_rate(self.import_rates, timestamp, "import")

    def export_rate_at(self, timestamp: datetime) -> TariffRatePeriod:
        """Return the export rate that applies to a timestamp."""
        return _single_matching_rate(self.export_rates, timestamp, "export")


@dataclass(frozen=True, slots=True)
class TimedEnergy:
    """Energy quantity assigned to the tariff period at its timestamp."""

    timestamp: datetime
    energy_kwh: float


def calculate_import_charge_nzd(
    tariff: EnergyTariff, timed_energy: Sequence[TimedEnergy]
) -> float:
    """Calculate import energy charges from timestamped kWh quantities."""
    return _calculate_energy_value_nzd(tariff.import_rate_at, timed_energy)


def calculate_export_revenue_nzd(
    tariff: EnergyTariff, timed_energy: Sequence[TimedEnergy]
) -> float:
    """Calculate export energy revenue from timestamped kWh quantities."""
    return _calculate_energy_value_nzd(tariff.export_rate_at, timed_energy)


def validate_tariff(tariff: EnergyTariff) -> None:
    """Validate static tariff fields."""
    if not tariff.tariff_id:
        raise TariffError("tariff_id must be a non-empty string.")
    if not tariff.name:
        raise TariffError("tariff name must be a non-empty string.")
    if not tariff.import_rates:
        raise TariffError(f"tariff {tariff.tariff_id} must include import rates.")
    if not tariff.export_rates:
        raise TariffError(f"tariff {tariff.tariff_id} must include export rates.")
    _validate_rates(tariff.import_rates, tariff.tariff_id, "import")
    _validate_rates(tariff.export_rates, tariff.tariff_id, "export")


def _calculate_energy_value_nzd(
    rate_lookup, timed_energy: Sequence[TimedEnergy]
) -> float:
    total_nzd = 0.0
    for item in timed_energy:
        if not math.isfinite(item.energy_kwh) or item.energy_kwh < 0:
            raise TariffError("energy_kwh must be finite and non-negative.")
        total_nzd += item.energy_kwh * rate_lookup(item.timestamp).price_nzd_per_kwh
    return total_nzd


def _single_matching_rate(
    rates: Sequence[TariffRatePeriod], timestamp: datetime, direction: str
) -> TariffRatePeriod:
    matches = tuple(rate for rate in rates if rate.matches(timestamp))
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise TariffError(
            f"No {direction} tariff rate matches {timestamp.isoformat()}."
        )
    names = ", ".join(rate.name for rate in matches)
    raise TariffError(
        f"Multiple {direction} tariff rates match {timestamp.isoformat()}: {names}."
    )


def _validate_rates(
    rates: Sequence[TariffRatePeriod], tariff_id: str, direction: str
) -> None:
    rate_names = set()
    for rate in rates:
        if not rate.name:
            raise TariffError(f"{tariff_id} {direction} rate name cannot be empty.")
        if rate.name in rate_names:
            raise TariffError(
                f"{tariff_id} {direction} rate names must be unique: {rate.name}."
            )
        rate_names.add(rate.name)
        _validate_months(rate.months, tariff_id, direction, rate.name)
        if not math.isfinite(rate.price_nzd_per_kwh) or rate.price_nzd_per_kwh < 0:
            raise TariffError(
                f"{tariff_id} {direction} rate {rate.name} price must be "
                "finite and non-negative."
            )


def _validate_months(
    months: Sequence[int], tariff_id: str, direction: str, rate_name: str
) -> None:
    if not months:
        raise TariffError(f"{tariff_id} {direction} rate {rate_name} needs months.")
    if len(set(months)) != len(months):
        raise TariffError(
            f"{tariff_id} {direction} rate {rate_name} months cannot repeat."
        )
    if any(not isinstance(month, int) or month < 1 or month > 12 for month in months):
        raise TariffError(
            f"{tariff_id} {direction} rate {rate_name} months must be 1 to 12."
        )
