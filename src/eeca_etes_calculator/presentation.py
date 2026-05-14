"""Shared presentation helpers for command-line and report outputs."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from operator import attrgetter

from eeca_etes_calculator.economics import AnnualCostBreakdown


@dataclass(frozen=True, slots=True)
class CostItem:
    """Cost breakdown item for consistent presentation ordering."""

    label: str
    value: Callable[[AnnualCostBreakdown], float]


COST_ITEMS = (
    CostItem("Electricity", attrgetter("electricity_nzd")),
    CostItem("Annualised CAPEX", attrgetter("annualised_capex_nzd")),
    CostItem("Fixed O&M", attrgetter("fixed_om_nzd")),
    CostItem("Variable O&M", attrgetter("variable_om_nzd")),
    CostItem("Total", attrgetter("total_nzd")),
)


def format_nzd_value(value: float) -> str:
    """Format an NZD amount without a currency prefix."""
    return f"{value:,.0f}"


def format_nzd(value: float) -> str:
    """Format an NZD amount with a currency prefix."""
    return f"NZD {format_nzd_value(value)}"


def format_nzd_per_year(value: float) -> str:
    """Format an annual NZD amount."""
    return f"{format_nzd(value)}/y"


def format_mwh_value(value_kwh: float) -> str:
    """Format a kWh value as MWh without a unit suffix."""
    return f"{value_kwh / 1000:,.1f}"


def format_mwh(value_kwh: float) -> str:
    """Format a kWh value as MWh."""
    return f"{format_mwh_value(value_kwh)} MWh"


def format_mwh_th(value_kwh: float) -> str:
    """Format a kWh thermal value as MWh_th."""
    return f"{format_mwh_value(value_kwh)} MWh_th"


def format_mw(value_kw: float) -> str:
    """Format a kW value as MW."""
    return f"{value_kw / 1000:,.1f} MW"


def format_percent(value: float, total: float, decimal_places: int = 1) -> str:
    """Format value divided by total as a percentage."""
    if total <= 0:
        return f"{0:.{decimal_places}%}"
    return f"{value / total:.{decimal_places}%}"


def format_text_list(values: Sequence[str]) -> str:
    """Format a short list of text values."""
    if not values:
        return "None"
    return ", ".join(values)
