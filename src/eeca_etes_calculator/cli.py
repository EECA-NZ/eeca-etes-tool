"""Command line interface for scenario runs."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Sequence

from eeca_etes_calculator.report import render_markdown_report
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
    if args.command == "report":
        return _report_command(args.scenario, args.output)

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

    report_parser = subparsers.add_parser(
        "report",
        help="Render a PDF report for a YAML project-vs-base scenario.",
    )
    report_parser.add_argument(
        "scenario",
        type=Path,
        help="Path to the scenario YAML file.",
    )
    report_parser.add_argument(
        "-o",
        "--output",
        type=Path,
        required=True,
        help="Path to write the PDF report. Must end with .pdf.",
    )
    return parser


def _run_command(scenario_path: Path) -> int:
    try:
        result = _load_result(scenario_path)
    except (FileNotFoundError, OSError, ScenarioError) as exc:
        print(f"etes-calc: {exc}", file=sys.stderr)
        return 1

    print(_format_result(result))
    return 0


def _report_command(scenario_path: Path, output_path: Path | None) -> int:
    if output_path is None:
        print("etes-calc: report output path is required.", file=sys.stderr)
        return 1
    if output_path.suffix.lower() != ".pdf":
        print("etes-calc: report output path must end with .pdf.", file=sys.stderr)
        return 1

    try:
        result = _load_result(scenario_path)
    except (FileNotFoundError, OSError, ScenarioError) as exc:
        print(f"etes-calc: {exc}", file=sys.stderr)
        return 1

    report = render_markdown_report(result)
    markdown_path = output_path.with_suffix(".md")

    try:
        markdown_path.parent.mkdir(parents=True, exist_ok=True)
        markdown_path.write_text(report + "\n", encoding="utf-8")
        _render_pdf_report(markdown_path, output_path)
    except subprocess.CalledProcessError as exc:
        print(f"etes-calc: {_format_quarto_error(exc)}", file=sys.stderr)
        return 1
    except (FileNotFoundError, OSError) as exc:
        print(f"etes-calc: {exc}", file=sys.stderr)
        return 1

    print(f"Markdown report written to {markdown_path}")
    print(f"PDF report written to {output_path}")
    return 0


def _load_result(scenario_path: Path) -> ProjectScenarioResult:
    config = load_project_scenario_config(scenario_path)
    return run_project_scenario(config)


def _render_pdf_report(markdown_path: Path, output_path: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="etes-calc-quarto-") as cache_dir_text:
        cache_dir = Path(cache_dir_text)
        env = os.environ.copy()
        env.update(
            {
                "TEXMFCONFIG": str(cache_dir / "texmf-config"),
                "TEXMFVAR": str(cache_dir / "texmf-var"),
                "XDG_CACHE_HOME": str(cache_dir / "xdg-cache"),
            }
        )
        subprocess.run(
            [
                "quarto",
                "render",
                markdown_path.name,
                "--to",
                "pdf",
                "--output",
                output_path.name,
            ],
            cwd=markdown_path.parent,
            check=True,
            capture_output=True,
            text=True,
            env=env,
        )


def _format_quarto_error(exc: subprocess.CalledProcessError) -> str:
    stderr = (exc.stderr or "").strip()
    if stderr:
        return f"quarto render failed: {stderr}"
    return f"quarto render failed with exit code {exc.returncode}."


def _format_result(result: ProjectScenarioResult) -> str:
    base = result.base_case.economics
    project = result.project.economics
    incremental = result.incremental
    total_project_heat_kwh = project.heat_supplied_kwh + project.unserved_heat_kwh
    etes_heat_share = _format_percent(
        project.etes.heat_supplied_kwh,
        total_project_heat_kwh,
    )
    failover_heat_share = _format_percent(
        project.failover.heat_supplied_kwh,
        total_project_heat_kwh,
    )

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
        "Annual cost breakdown (NZD/y)",
        _format_row("Cost item", "Base case", "Project", "Incremental"),
        _format_row(
            "Electricity",
            _format_nzd(base.costs.electricity_nzd),
            _format_nzd(project.costs.electricity_nzd),
            _format_nzd(incremental.costs.electricity_nzd),
        ),
        _format_row(
            "Annualised CAPEX",
            _format_nzd(base.costs.annualised_capex_nzd),
            _format_nzd(project.costs.annualised_capex_nzd),
            _format_nzd(incremental.costs.annualised_capex_nzd),
        ),
        _format_row(
            "Fixed O&M",
            _format_nzd(base.costs.fixed_om_nzd),
            _format_nzd(project.costs.fixed_om_nzd),
            _format_nzd(incremental.costs.fixed_om_nzd),
        ),
        _format_row(
            "Variable O&M",
            _format_nzd(base.costs.variable_om_nzd),
            _format_nzd(project.costs.variable_om_nzd),
            _format_nzd(incremental.costs.variable_om_nzd),
        ),
        _format_row(
            "Total",
            _format_nzd(base.costs.total_nzd),
            _format_nzd(project.costs.total_nzd),
            _format_nzd(incremental.costs.total_nzd),
        ),
        "",
        "Project heat supply",
        f"ETES: {_format_mwh(project.etes.heat_supplied_kwh)} MWh_th "
        f"({etes_heat_share})",
        f"Direct electric failover: "
        f"{_format_mwh(project.failover.heat_supplied_kwh)} MWh_th "
        f"({failover_heat_share})",
        f"Unserved after failover: "
        f"{_format_mwh(incremental.project_unmet_heat_kwh)} MWh_th",
        "",
        "Project electricity input",
        f"ETES charging: {_format_mwh(project.etes.electricity_input_kwh)} MWh",
        f"Direct electric failover: "
        f"{_format_mwh(project.failover.electricity_input_kwh)} MWh",
        f"Total project electricity: {_format_mwh(project.electricity_input_kwh)} MWh",
        "",
        "ETES store",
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


def _format_percent(value: float, total: float) -> str:
    if total <= 0:
        return "0.0%"
    return f"{value / total:.1%}"


if __name__ == "__main__":
    raise SystemExit(main())
