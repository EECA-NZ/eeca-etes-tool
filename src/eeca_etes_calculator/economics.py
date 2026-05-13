"""Simple annual economics calculations for ETES simulation results."""

from __future__ import annotations

import math
from dataclasses import dataclass

from eeca_etes_calculator.simulation import SimulationResult


class EconomicsError(ValueError):
    """Raised when economics inputs cannot be evaluated."""


@dataclass(frozen=True, slots=True)
class AnnualCostAssumptions:
    """Case-specific economic assumptions for annual screening costs."""

    capex_nzd: float
    asset_life_years: int
    tariff_id: str
    fixed_om_nzd_per_year: float = 0.0
    variable_om_nzd_per_kwh_th: float = 0.0


@dataclass(frozen=True, slots=True)
class AnnualCostBreakdown:
    """Annualised cost components."""

    annualised_capex_nzd: float
    electricity_nzd: float
    fixed_om_nzd: float
    variable_om_nzd: float
    total_nzd: float


@dataclass(frozen=True, slots=True)
class AnnualEconomicsResult:
    """Annual economics calculated from deterministic energy outputs."""

    assumptions: AnnualCostAssumptions
    discount_rate: float
    costs: AnnualCostBreakdown
    heat_supplied_kwh: float
    electricity_input_kwh: float

    @property
    def levelised_cost_nzd_per_kwh_th(self) -> float | None:
        """Total annual cost divided by supplied thermal energy."""
        if self.heat_supplied_kwh == 0:
            return None
        return self.costs.total_nzd / self.heat_supplied_kwh

    @property
    def levelised_cost_nzd_per_mwh_th(self) -> float | None:
        """Total annual cost per supplied thermal MWh."""
        cost_per_kwh = self.levelised_cost_nzd_per_kwh_th
        if cost_per_kwh is None:
            return None
        return cost_per_kwh * 1000.0


def calculate_annual_economics(
    simulation_result: SimulationResult,
    assumptions: AnnualCostAssumptions,
    discount_rate: float,
    electricity_cost_nzd: float,
) -> AnnualEconomicsResult:
    """Calculate simple annual economics from a deterministic simulation result."""
    return calculate_annual_costs(
        heat_supplied_kwh=simulation_result.summary.energy.supplied_heat_kwh,
        electricity_input_kwh=simulation_result.summary.energy.electricity_input_kwh,
        assumptions=assumptions,
        discount_rate=discount_rate,
        electricity_cost_nzd=electricity_cost_nzd,
    )


def calculate_annual_costs(
    heat_supplied_kwh: float,
    electricity_input_kwh: float,
    assumptions: AnnualCostAssumptions,
    discount_rate: float,
    electricity_cost_nzd: float,
) -> AnnualEconomicsResult:
    """Calculate annual economics from supplied heat and electricity input."""
    _validate_assumptions(assumptions)
    _validate_non_negative(discount_rate, "discount_rate")
    _validate_non_negative(heat_supplied_kwh, "heat_supplied_kwh")
    _validate_non_negative(electricity_input_kwh, "electricity_input_kwh")
    _validate_non_negative(electricity_cost_nzd, "electricity_cost_nzd")

    annualised_capex_nzd = annualise_capex(
        assumptions.capex_nzd,
        assumptions.asset_life_years,
        discount_rate,
    )
    variable_om_nzd = heat_supplied_kwh * assumptions.variable_om_nzd_per_kwh_th
    total_nzd = (
        annualised_capex_nzd
        + electricity_cost_nzd
        + assumptions.fixed_om_nzd_per_year
        + variable_om_nzd
    )

    return AnnualEconomicsResult(
        assumptions=assumptions,
        discount_rate=discount_rate,
        costs=AnnualCostBreakdown(
            annualised_capex_nzd=annualised_capex_nzd,
            electricity_nzd=electricity_cost_nzd,
            fixed_om_nzd=assumptions.fixed_om_nzd_per_year,
            variable_om_nzd=variable_om_nzd,
            total_nzd=total_nzd,
        ),
        heat_supplied_kwh=heat_supplied_kwh,
        electricity_input_kwh=electricity_input_kwh,
    )


def annualise_capex(
    capex_nzd: float, asset_life_years: int, discount_rate: float
) -> float:
    """Annualise upfront capex using a capital recovery factor."""
    _validate_non_negative(capex_nzd, "capex_nzd")
    _validate_asset_life(asset_life_years)
    _validate_non_negative(discount_rate, "discount_rate")

    if discount_rate == 0:
        return capex_nzd / asset_life_years

    growth_factor = (1.0 + discount_rate) ** asset_life_years
    capital_recovery_factor = (discount_rate * growth_factor) / (growth_factor - 1.0)
    return capex_nzd * capital_recovery_factor


def _validate_assumptions(assumptions: AnnualCostAssumptions) -> None:
    if not assumptions.tariff_id:
        raise EconomicsError("tariff_id must be a non-empty string.")
    _validate_non_negative(assumptions.capex_nzd, "capex_nzd")
    _validate_asset_life(assumptions.asset_life_years)
    _validate_non_negative(assumptions.fixed_om_nzd_per_year, "fixed_om_nzd_per_year")
    _validate_non_negative(
        assumptions.variable_om_nzd_per_kwh_th,
        "variable_om_nzd_per_kwh_th",
    )


def _validate_asset_life(asset_life_years: int) -> None:
    if not isinstance(asset_life_years, int) or asset_life_years <= 0:
        raise EconomicsError("asset_life_years must be a positive integer.")


def _validate_non_negative(value: float, field_name: str) -> None:
    if not math.isfinite(value) or value < 0:
        raise EconomicsError(f"{field_name} must be finite and non-negative.")
