"""Tests for time-of-use electricity tariffs."""

from datetime import datetime, time

import pytest

from eeca_etes_calculator.tariff import (
    EnergyTariff,
    TariffError,
    TariffRatePeriod,
    TimedEnergy,
    calculate_export_revenue_nzd,
    calculate_import_charge_nzd,
)


def test_tariff_rates_apply_by_season_and_time_of_day():
    """Import rates should distinguish season and day/night periods."""
    tariff = _tou_tariff()

    assert tariff.import_rate_at(datetime(2026, 1, 1, 12)).name == "summer_day"
    assert tariff.import_rate_at(datetime(2026, 1, 1, 23)).name == "summer_night"
    assert tariff.import_rate_at(datetime(2026, 7, 1, 12)).name == "winter_day"
    assert tariff.import_rate_at(datetime(2026, 7, 1, 6, 59)).name == "winter_night"


def test_calculate_import_charge_uses_timestamped_rates():
    """Import cost should use the matching rate for each timestamp."""
    charge = calculate_import_charge_nzd(
        _tou_tariff(),
        (
            TimedEnergy(datetime(2026, 1, 1, 12), 10),
            TimedEnergy(datetime(2026, 1, 1, 23), 5),
            TimedEnergy(datetime(2026, 7, 1, 12), 2),
        ),
    )

    assert charge == pytest.approx(3.10)


def test_calculate_export_revenue_uses_export_rates():
    """Export revenue should use the export side of the tariff."""
    revenue = calculate_export_revenue_nzd(
        _tou_tariff(),
        (
            TimedEnergy(datetime(2026, 1, 1, 12), 10),
            TimedEnergy(datetime(2026, 7, 1, 12), 10),
        ),
    )

    assert revenue == pytest.approx(1.20)


def test_tariff_rate_lookup_rejects_missing_periods():
    """A timestamp should be covered by exactly one rate."""
    tariff = EnergyTariff(
        tariff_id="missing",
        name="Missing winter tariff",
        import_rates=(
            TariffRatePeriod(
                name="summer",
                months=(1,),
                start_time=time(0, 0),
                end_time=time(0, 0),
                price_nzd_per_kwh=0.2,
            ),
        ),
        export_rates=(
            TariffRatePeriod(
                name="summer_export",
                months=(1,),
                start_time=time(0, 0),
                end_time=time(0, 0),
                price_nzd_per_kwh=0.1,
            ),
        ),
    )

    with pytest.raises(TariffError, match="No import tariff rate"):
        tariff.import_rate_at(datetime(2026, 7, 1, 12))


def test_tariff_rate_lookup_rejects_ambiguous_periods():
    """Overlapping tariff periods should not be silently resolved."""
    tariff = EnergyTariff(
        tariff_id="overlap",
        name="Overlapping tariff",
        import_rates=(
            TariffRatePeriod(
                name="first",
                months=(1,),
                start_time=time(0, 0),
                end_time=time(0, 0),
                price_nzd_per_kwh=0.2,
            ),
            TariffRatePeriod(
                name="second",
                months=(1,),
                start_time=time(7, 0),
                end_time=time(23, 0),
                price_nzd_per_kwh=0.3,
            ),
        ),
        export_rates=(
            TariffRatePeriod(
                name="export",
                months=(1,),
                start_time=time(0, 0),
                end_time=time(0, 0),
                price_nzd_per_kwh=0.1,
            ),
        ),
    )

    with pytest.raises(TariffError, match="Multiple import tariff rates"):
        tariff.import_rate_at(datetime(2026, 1, 1, 12))


def _tou_tariff() -> EnergyTariff:
    return EnergyTariff(
        tariff_id="tou",
        name="Time-of-use tariff",
        import_rates=(
            TariffRatePeriod(
                name="summer_day",
                months=(1, 2, 3, 10, 11, 12),
                start_time=time(7, 0),
                end_time=time(23, 0),
                price_nzd_per_kwh=0.20,
            ),
            TariffRatePeriod(
                name="summer_night",
                months=(1, 2, 3, 10, 11, 12),
                start_time=time(23, 0),
                end_time=time(7, 0),
                price_nzd_per_kwh=0.10,
            ),
            TariffRatePeriod(
                name="winter_day",
                months=(4, 5, 6, 7, 8, 9),
                start_time=time(7, 0),
                end_time=time(23, 0),
                price_nzd_per_kwh=0.30,
            ),
            TariffRatePeriod(
                name="winter_night",
                months=(4, 5, 6, 7, 8, 9),
                start_time=time(23, 0),
                end_time=time(7, 0),
                price_nzd_per_kwh=0.15,
            ),
        ),
        export_rates=(
            TariffRatePeriod(
                name="summer_export",
                months=(1, 2, 3, 10, 11, 12),
                start_time=time(0, 0),
                end_time=time(0, 0),
                price_nzd_per_kwh=0.05,
            ),
            TariffRatePeriod(
                name="winter_export",
                months=(4, 5, 6, 7, 8, 9),
                start_time=time(0, 0),
                end_time=time(0, 0),
                price_nzd_per_kwh=0.07,
            ),
        ),
    )
