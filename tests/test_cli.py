"""Tests for the command line interface."""

from pathlib import Path

from eeca_etes_calculator.cli import main

SAMPLE_SCENARIO_YAML = (
    Path(__file__).resolve().parents[1]
    / "sample_data"
    / "generic_dairy_etes_scenario.yaml"
)


def test_cli_run_prints_scenario_summary(capsys):
    """The CLI should run a scenario and print key comparison metrics."""
    exit_code = main(["run", str(SAMPLE_SCENARIO_YAML)])

    captured = capsys.readouterr()
    assert exit_code == 0
    assert captured.err == ""
    assert "Scenario: Generic dairy ETES screen" in captured.out
    assert "Heat supplied (MWh_th)" in captured.out
    assert "Electricity cost (NZD/y)" in captured.out
    assert "Project unmet heat:" in captured.out


def test_cli_run_returns_error_for_missing_scenario(capsys):
    """Missing scenario files should produce a non-zero CLI result."""
    exit_code = main(["run", "missing-scenario.yaml"])

    captured = capsys.readouterr()
    assert exit_code == 1
    assert captured.out == ""
    assert "missing-scenario.yaml" in captured.err
