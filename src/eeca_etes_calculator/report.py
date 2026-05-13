"""Markdown report rendering for scenario results."""

from __future__ import annotations

from collections.abc import Sequence

from eeca_etes_calculator.economics import AnnualCostBreakdown
from eeca_etes_calculator.scenario import ProjectScenarioResult


def render_markdown_report(result: ProjectScenarioResult) -> str:
    """Render a scenario result as a Markdown report."""
    base = result.base_case.economics
    project = result.project.economics
    incremental = result.incremental
    total_project_heat_kwh = project.heat_supplied_kwh + project.unserved_heat_kwh

    lines = [
        f"# {result.config.name}",
        "",
        "## Executive Summary",
        "",
        f"- Base case: {result.base_case.config.name}.",
        f"- Project: {result.project.config.name}.",
        f"- Demand profile: `{result.config.demand_profile_path}`.",
        f"- {_format_total_cost_sentence(incremental.costs.total_nzd)}",
        f"- {_format_electricity_cost_sentence(incremental.costs.electricity_nzd)}",
        f"- ETES supplies {_format_mwh_th(project.etes.heat_supplied_kwh)} "
        f"({_format_percent(project.etes.heat_supplied_kwh, total_project_heat_kwh)}) "
        "of project heat demand before failover.",
        "",
        "## Headline Metrics",
        "",
        _markdown_table(
            ("Metric", "Base case", "Project", "Incremental"),
            (
                (
                    "Heat supplied",
                    _format_mwh_th(base.heat_supplied_kwh),
                    _format_mwh_th(project.heat_supplied_kwh),
                    _format_mwh_th(incremental.heat_supplied_kwh),
                ),
                (
                    "Electricity input",
                    _format_mwh(base.electricity_input_kwh),
                    _format_mwh(project.electricity_input_kwh),
                    _format_mwh(incremental.electricity_input_kwh),
                ),
                (
                    "Electricity cost",
                    _format_nzd_per_year(base.costs.electricity_nzd),
                    _format_nzd_per_year(project.costs.electricity_nzd),
                    _format_nzd_per_year(incremental.costs.electricity_nzd),
                ),
                (
                    "Total cost",
                    _format_nzd_per_year(base.costs.total_nzd),
                    _format_nzd_per_year(project.costs.total_nzd),
                    _format_nzd_per_year(incremental.costs.total_nzd),
                ),
            ),
        ),
        "",
        "## Annual Cost Breakdown",
        "",
        _annual_cost_table(
            "Cost item",
            ("Base case", base.costs),
            ("Project", project.costs),
            ("Incremental", incremental.costs),
        ),
        "",
        "## Project Component Costs",
        "",
        _annual_cost_table(
            "Cost item",
            ("ETES", project.etes.costs),
            ("Failover", project.failover.costs),
            ("Project total", project.costs),
        ),
        "",
        "## Project Heat Supply",
        "",
        _markdown_table(
            ("Component", "Heat", "Share"),
            (
                (
                    "ETES",
                    _format_mwh_th(project.etes.heat_supplied_kwh),
                    _format_percent(
                        project.etes.heat_supplied_kwh,
                        total_project_heat_kwh,
                    ),
                ),
                (
                    "Direct electric failover",
                    _format_mwh_th(project.failover.heat_supplied_kwh),
                    _format_percent(
                        project.failover.heat_supplied_kwh,
                        total_project_heat_kwh,
                    ),
                ),
                (
                    "Unserved after failover",
                    _format_mwh_th(project.unserved_heat_kwh),
                    _format_percent(project.unserved_heat_kwh, total_project_heat_kwh),
                ),
                ("Total", _format_mwh_th(total_project_heat_kwh), "100.0%"),
            ),
        ),
        "",
        "## Electricity Input",
        "",
        _markdown_table(
            ("Component", "Electricity input"),
            (
                ("Base case", _format_mwh(base.electricity_input_kwh)),
                ("ETES charging", _format_mwh(project.etes.electricity_input_kwh)),
                (
                    "Direct electric failover",
                    _format_mwh(project.failover.electricity_input_kwh),
                ),
                ("Project total", _format_mwh(project.electricity_input_kwh)),
                ("Incremental", _format_mwh(incremental.electricity_input_kwh)),
            ),
        ),
        "",
        "## ETES Store And Dispatch",
        "",
        _markdown_table(
            ("Item", "Value"),
            (
                ("Dispatch strategy", result.project.config.dispatch_strategy.name),
                (
                    "Charge tariff rates",
                    _format_text_list(
                        result.project.config.dispatch_strategy.charge_rate_names
                    ),
                ),
                (
                    "Storage capacity",
                    _format_mwh_th(result.project.config.store.storage_capacity_kwh),
                ),
                (
                    "Charge power",
                    _format_mw(result.project.config.store.charge_power_kw_e),
                ),
                (
                    "Discharge power",
                    _format_mw(result.project.config.store.discharge_power_kw_th),
                ),
                (
                    "Round-trip efficiency",
                    _format_percent(
                        result.project.config.store.round_trip_efficiency,
                        1,
                    ),
                ),
                (
                    "Standing loss",
                    _format_percent(
                        result.project.config.store.standing_loss_fraction_per_hour,
                        1,
                        decimal_places=2,
                    )
                    + " per hour",
                ),
                (
                    "Initial state of charge",
                    _format_mwh_th(result.project.config.store.initial_soc_kwh),
                ),
                (
                    "Final state of charge",
                    _format_mwh_th(result.project.simulation.summary.final_soc_kwh),
                ),
            ),
        ),
    ]
    return "\n".join(lines)


def _annual_cost_table(
    first_header: str,
    first: tuple[str, AnnualCostBreakdown],
    second: tuple[str, AnnualCostBreakdown],
    third: tuple[str, AnnualCostBreakdown],
) -> str:
    return _markdown_table(
        (first_header, first[0], second[0], third[0]),
        (
            _cost_row("Electricity", first[1], second[1], third[1]),
            _cost_row("Annualised CAPEX", first[1], second[1], third[1]),
            _cost_row("Fixed O&M", first[1], second[1], third[1]),
            _cost_row("Variable O&M", first[1], second[1], third[1]),
            _cost_row("Total", first[1], second[1], third[1]),
        ),
    )


def _cost_row(
    label: str,
    first: AnnualCostBreakdown,
    second: AnnualCostBreakdown,
    third: AnnualCostBreakdown,
) -> tuple[str, str, str, str]:
    return (
        label,
        _format_nzd_per_year(_cost_value(label, first)),
        _format_nzd_per_year(_cost_value(label, second)),
        _format_nzd_per_year(_cost_value(label, third)),
    )


def _cost_value(label: str, costs: AnnualCostBreakdown) -> float:
    if label == "Electricity":
        return costs.electricity_nzd
    if label == "Annualised CAPEX":
        return costs.annualised_capex_nzd
    if label == "Fixed O&M":
        return costs.fixed_om_nzd
    if label == "Variable O&M":
        return costs.variable_om_nzd
    return costs.total_nzd


def _markdown_table(
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
) -> str:
    header_line = "| " + " | ".join(_escape_cell(header) for header in headers) + " |"
    separator_line = "| " + " | ".join("---" for _ in headers) + " |"
    row_lines = [
        "| " + " | ".join(_escape_cell(value) for value in row) + " |" for row in rows
    ]
    return "\n".join((header_line, separator_line, *row_lines))


def _escape_cell(value: str) -> str:
    return value.replace("|", "\\|")


def _format_total_cost_sentence(delta_nzd: float) -> str:
    if delta_nzd < 0:
        return (
            "Project annual total cost is "
            f"{_format_nzd(abs(delta_nzd))}/y lower than the base case."
        )
    if delta_nzd > 0:
        return (
            "Project annual total cost is "
            f"{_format_nzd(delta_nzd)}/y higher than the base case."
        )
    return "Project annual total cost matches the base case."


def _format_electricity_cost_sentence(delta_nzd: float) -> str:
    if delta_nzd < 0:
        return (
            "Project electricity cost is "
            f"{_format_nzd(abs(delta_nzd))}/y lower than the base case."
        )
    if delta_nzd > 0:
        return (
            "Project electricity cost is "
            f"{_format_nzd(delta_nzd)}/y higher than the base case."
        )
    return "Project electricity cost matches the base case."


def _format_nzd(value: float) -> str:
    return f"NZD {value:,.0f}"


def _format_nzd_per_year(value: float) -> str:
    return f"{_format_nzd(value)}/y"


def _format_mwh(value_kwh: float) -> str:
    return f"{value_kwh / 1000:,.1f} MWh"


def _format_mwh_th(value_kwh: float) -> str:
    return f"{value_kwh / 1000:,.1f} MWh_th"


def _format_mw(value_kw: float) -> str:
    return f"{value_kw / 1000:,.1f} MW"


def _format_percent(value: float, total: float, decimal_places: int = 1) -> str:
    if total <= 0:
        return f"{0:.{decimal_places}%}"
    return f"{value / total:.{decimal_places}%}"


def _format_text_list(values: Sequence[str]) -> str:
    if not values:
        return "None"
    return ", ".join(values)
