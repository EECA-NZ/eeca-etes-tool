"""Tests for Markdown scenario report rendering."""

from pathlib import Path

from eeca_etes_calculator.report import render_markdown_report
from eeca_etes_calculator.scenario import (
    load_project_scenario_config,
    run_project_scenario,
)

SAMPLE_SCENARIO_YAML = (
    Path(__file__).resolve().parents[1]
    / "sample_data"
    / "generic_dairy_etes_scenario.yaml"
)


def test_render_markdown_report_contains_auditable_sections():
    """The report should expose the main comparison and project breakdowns."""
    result = run_project_scenario(load_project_scenario_config(SAMPLE_SCENARIO_YAML))

    report = render_markdown_report(result)

    assert report.startswith("# Generic dairy ETES screen\n")
    assert "## Executive Summary" in report
    assert "## Headline Metrics" in report
    assert "## Annual Cost Breakdown" in report
    assert "## Project Component Costs" in report
    assert "## Project Heat Supply" in report
    assert "## Electricity Input" in report
    assert "## ETES Store And Dispatch" in report
    assert (
        "Project annual total cost is NZD 1,826,671/y lower than the base case."
        in report
    )
    assert "| Total cost | NZD 61,432,598/y | NZD 59,605,926/y |" in report
    assert "| Annualised CAPEX | NZD 0/y | NZD 3,775,717/y |" in report
    assert "| ETES | 242,156.6 MWh_th | 64.8% |" in report
    assert "| Direct electric failover | 131,564.3 MWh_th | 35.2% |" in report
    assert "| Standing loss | 0.05% per hour |" in report


def test_render_markdown_report_has_markdown_tables():
    """Generated report tables should have Markdown header separators."""
    result = run_project_scenario(load_project_scenario_config(SAMPLE_SCENARIO_YAML))

    report = render_markdown_report(result)

    assert "| Metric | Base case | Project | Incremental |" in report
    assert "| --- | --- | --- | --- |" in report
    assert "| Component | Electricity input |" in report
    assert "| --- | --- |" in report
