"""Command line interface for scenario runs."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

from eeca_etes_calculator.scenario import (
    ProjectScenarioResult,
    ScenarioError,
    load_project_scenario_config,
    run_project_scenario,
)


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line interface."""
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.command == "run":
        return _run_command(args.scenario)

    parser.error("No command supplied.")
    return 2


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="etes-calc",
        description="Run EECA ETES calculator scenarios.",
    )
    subparsers = parser.add_subparsers(dest="command")

    run_parser = subparsers.add_parser(
        "run",
        help="Run a YAML project-vs-base scenario.",
    )
    run_parser.add_argument(
        "scenario",
        type=Path,
        help="Path to the scenario YAML file.",
    )
    return parser


def _run_command(scenario_path: Path) -> int:
    try:
        config = load_project_scenario_config(scenario_path)
        result = run_project_scenario(config)
    except (FileNotFoundError, OSError, ScenarioError) as exc:
        print(f"etes-calc: {exc}", file=sys.stderr)
        return 1

    print(_format_result(result))
    return 0


def _format_result(result: ProjectScenarioResult) -> str:
    base = result.base_case.economics
    project = result.project.economics
    incremental = result.incremental

    lines = [
        f"Scenario: {result.config.name}",
        f"Demand profile: {result.config.demand_profile_path}",
        f"Base case: {result.base_case.config.name}",
        f"Project: {result.project.config.name}",
        "",
        _format_row("Metric", "Base case", "Project", "Incremental"),
        _format_row(
            "Heat supplied (MWh_th)",
            _format_mwh(base.heat_supplied_kwh),
            _format_mwh(project.heat_supplied_kwh),
            _format_mwh(incremental.heat_supplied_kwh),
        ),
        _format_row(
            "Electricity input (MWh)",
            _format_mwh(base.electricity_input_kwh),
            _format_mwh(project.electricity_input_kwh),
            _format_mwh(incremental.electricity_input_kwh),
        ),
        _format_row(
            "Electricity cost (NZD/y)",
            _format_nzd(base.costs.electricity_nzd),
            _format_nzd(project.costs.electricity_nzd),
            _format_nzd(incremental.costs.electricity_nzd),
        ),
        _format_row(
            "Total cost (NZD/y)",
            _format_nzd(base.costs.total_nzd),
            _format_nzd(project.costs.total_nzd),
            _format_nzd(incremental.costs.total_nzd),
        ),
        "",
        f"Project unmet heat: {_format_mwh(incremental.project_unmet_heat_kwh)} MWh_th",
        f"Final state of charge: "
        f"{_format_mwh(result.project.simulation.summary.final_soc_kwh)} MWh_th",
    ]
    return "\n".join(lines)


def _format_row(metric: str, base: str, project: str, incremental: str) -> str:
    return f"{metric:<28} {base:>16} {project:>16} {incremental:>16}"


def _format_mwh(value_kwh: float) -> str:
    return f"{value_kwh / 1000:,.1f}"


def _format_nzd(value: float) -> str:
    return f"{value:,.0f}"


if __name__ == "__main__":
    raise SystemExit(main())
