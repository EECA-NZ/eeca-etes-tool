"""Tests for annual ETES economics calculations."""

from io import StringIO

import pytest

from eeca_etes_calculator.economics import (
    AnnualCostAssumptions,
    EconomicsError,
    annualise_capex,
    calculate_annual_costs,
    calculate_annual_economics,
)
from eeca_etes_calculator.input_contract import read_demand_profile_csv
from eeca_etes_calculator.simulation import EtesStoreConfig, simulate_etes_store


def test_annualise_capex_uses_capital_recovery_factor():
    """Discounted annualised capex should use a capital recovery factor."""
    annualised_capex = annualise_capex(
        capex_nzd=1_000_000,
        asset_life_years=10,
        discount_rate=0.07,
    )

    assert annualised_capex == pytest.approx(142_377.502727)


def test_annualise_capex_handles_zero_discount_rate():
    """Zero discount rate should annualise capex by straight-line life."""
    annualised_capex = annualise_capex(
        capex_nzd=1_000_000,
        asset_life_years=10,
        discount_rate=0,
    )

    assert annualised_capex == 100_000


def test_calculate_annual_economics_returns_cost_breakdown():
    """Annual economics should consume deterministic simulation outputs."""
    simulation_result = _simulate_profile(
        "timestamp,heat_kw:steam:medium=steam:temp_c=220\n"
        "2026-01-01T00:00:00+13:00,5\n"
        "2026-01-01T01:00:00+13:00,5\n"
    )
    assumptions = AnnualCostAssumptions(
        capex_nzd=1_000,
        asset_life_years=10,
        electricity_price_nzd_per_kwh=0.20,
        fixed_om_nzd_per_year=50,
        variable_om_nzd_per_kwh_th=0.01,
    )

    result = calculate_annual_economics(simulation_result, assumptions, 0)

    assert result.heat_supplied_kwh == 10
    assert result.discount_rate == 0
    assert result.electricity_input_kwh == pytest.approx(18.75)
    assert result.costs.annualised_capex_nzd == 100
    assert result.costs.electricity_nzd == pytest.approx(3.75)
    assert result.costs.fixed_om_nzd == 50
    assert result.costs.variable_om_nzd == pytest.approx(0.10)
    assert result.costs.total_nzd == pytest.approx(153.85)
    assert result.levelised_cost_nzd_per_kwh_th == pytest.approx(15.385)
    assert result.levelised_cost_nzd_per_mwh_th == pytest.approx(15_385)


def test_calculate_annual_costs_returns_cost_breakdown_without_simulation():
    """Annual costs should also be calculable from direct energy quantities."""
    assumptions = AnnualCostAssumptions(
        capex_nzd=1_000,
        asset_life_years=10,
        electricity_price_nzd_per_kwh=0.20,
        fixed_om_nzd_per_year=50,
        variable_om_nzd_per_kwh_th=0.01,
    )

    result = calculate_annual_costs(
        heat_supplied_kwh=10,
        electricity_input_kwh=12,
        assumptions=assumptions,
        discount_rate=0,
    )

    assert result.costs.total_nzd == pytest.approx(152.50)
    assert result.levelised_cost_nzd_per_mwh_th == pytest.approx(15_250)


def test_calculate_annual_economics_handles_zero_supplied_heat():
    """Levelised cost should be absent when no heat is supplied."""
    simulation_result = _simulate_profile(
        "timestamp,heat_kw:steam:medium=steam:temp_c=220\n"
        "2026-01-01T00:00:00+13:00,0\n"
    )
    assumptions = AnnualCostAssumptions(
        capex_nzd=1_000,
        asset_life_years=10,
        electricity_price_nzd_per_kwh=0.20,
    )

    result = calculate_annual_economics(simulation_result, assumptions, 0)

    assert result.heat_supplied_kwh == 0
    assert result.levelised_cost_nzd_per_kwh_th is None
    assert result.levelised_cost_nzd_per_mwh_th is None


def test_calculate_annual_economics_rejects_negative_assumptions():
    """Economic assumptions should be finite and non-negative."""
    simulation_result = _simulate_profile(
        "timestamp,heat_kw:steam:medium=steam:temp_c=220\n"
        "2026-01-01T00:00:00+13:00,5\n"
    )
    assumptions = AnnualCostAssumptions(
        capex_nzd=1_000,
        asset_life_years=10,
        electricity_price_nzd_per_kwh=-0.20,
    )

    with pytest.raises(EconomicsError, match="electricity_price_nzd_per_kwh"):
        calculate_annual_economics(simulation_result, assumptions, 0)


def _simulate_profile(csv_text: str):
    profile = read_demand_profile_csv(StringIO(csv_text))
    config = EtesStoreConfig(
        storage_capacity_kwh=10,
        charge_power_kw_e=10,
        discharge_power_kw_th=10,
        round_trip_efficiency=0.8,
        standing_loss_fraction_per_hour=0,
    )
    return simulate_etes_store(profile, config)
