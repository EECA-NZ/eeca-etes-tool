"""Tests for the command line interface."""

import shutil
import subprocess
from pathlib import Path

import pytest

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
    assert "Annual cost breakdown (NZD/y)" in captured.out
    assert "Annualised CAPEX" in captured.out
    assert "Project heat supply" in captured.out
    assert "ETES: 242,156.6 MWh_th" in captured.out
    assert "Direct electric failover: 131,564.3 MWh_th" in captured.out
    assert "Unserved after failover: 0.0 MWh_th" in captured.out
    assert "Project electricity input" in captured.out
    assert "ETES charging: 286,467.1 MWh" in captured.out


def test_cli_run_returns_error_for_missing_scenario(capsys):
    """Missing scenario files should produce a non-zero CLI result."""
    exit_code = main(["run", "missing-scenario.yaml"])

    captured = capsys.readouterr()
    assert exit_code == 1
    assert captured.out == ""
    assert "missing-scenario.yaml" in captured.err


def test_cli_report_writes_markdown_and_pdf_report(tmp_path, capsys, monkeypatch):
    """The CLI should write Markdown and render it to PDF with Quarto."""
    output_path = tmp_path / "reports" / "generic-dairy-report.pdf"
    calls = []

    def fake_quarto_run(command, **kwargs):
        calls.append(
            {
                "command": command,
                "cwd": kwargs["cwd"],
                "check": kwargs["check"],
                "capture_output": kwargs["capture_output"],
                "text": kwargs["text"],
                "env": kwargs["env"],
            }
        )
        (Path(kwargs["cwd"]) / "generic-dairy-report.pdf").write_text(
            "PDF placeholder",
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr("eeca_etes_calculator.cli.subprocess.run", fake_quarto_run)

    exit_code = main(
        [
            "report",
            str(SAMPLE_SCENARIO_YAML),
            "--output",
            str(output_path),
        ]
    )

    captured = capsys.readouterr()
    markdown_path = output_path.with_suffix(".md")
    report = markdown_path.read_text(encoding="utf-8")
    assert exit_code == 0
    assert captured.err == ""
    assert f"Markdown report written to {markdown_path}" in captured.out
    assert f"PDF report written to {output_path}" in captured.out
    assert output_path.read_text(encoding="utf-8") == "PDF placeholder"
    assert calls == [
        {
            "command": [
                "quarto",
                "render",
                "generic-dairy-report.md",
                "--to",
                "pdf",
                "--output",
                "generic-dairy-report.pdf",
            ],
            "cwd": output_path.parent,
            "check": True,
            "capture_output": True,
            "text": True,
            "env": calls[0]["env"],
        }
    ]
    assert "TEXMFVAR" in calls[0]["env"]
    assert "TEXMFCONFIG" in calls[0]["env"]
    assert "XDG_CACHE_HOME" in calls[0]["env"]
    assert "# Generic dairy ETES screen" in report
    assert "## Executive Summary" in report
    assert "## Annual Cost Breakdown" in report
    assert "## Project Component Costs" in report
    assert "| Annualised CAPEX | NZD 0/y | NZD 3,775,717/y |" in report
    assert "| ETES | 242,156.6 MWh_th | 64.8% |" in report
    assert "| Direct electric failover | 131,564.3 MWh_th | 35.2% |" in report
    assert "| Storage capacity | 500.0 MWh_th |" in report


def test_cli_report_surfaces_quarto_render_errors(tmp_path, capsys, monkeypatch):
    """Quarto stderr should be visible when PDF rendering fails."""
    output_path = tmp_path / "generic-dairy-report.pdf"

    def fake_quarto_run(command, **_kwargs):
        raise subprocess.CalledProcessError(
            returncode=1,
            cmd=command,
            stderr="missing PDF engine",
        )

    monkeypatch.setattr("eeca_etes_calculator.cli.subprocess.run", fake_quarto_run)

    exit_code = main(
        [
            "report",
            str(SAMPLE_SCENARIO_YAML),
            "--output",
            str(output_path),
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 1
    assert captured.out == ""
    assert "quarto render failed: missing PDF engine" in captured.err
    assert output_path.with_suffix(".md").exists()
    assert not output_path.exists()


def test_cli_report_surfaces_missing_quarto_executable(tmp_path, capsys, monkeypatch):
    """A missing Quarto executable should produce a clear non-zero CLI result."""
    output_path = tmp_path / "generic-dairy-report.pdf"

    def fake_quarto_run(_command, **_kwargs):
        raise FileNotFoundError("quarto")

    monkeypatch.setattr("eeca_etes_calculator.cli.subprocess.run", fake_quarto_run)

    exit_code = main(
        [
            "report",
            str(SAMPLE_SCENARIO_YAML),
            "--output",
            str(output_path),
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 1
    assert captured.out == ""
    assert "quarto" in captured.err
    assert output_path.with_suffix(".md").exists()
    assert not output_path.exists()


def test_cli_report_rejects_non_pdf_output(tmp_path, capsys):
    """Report output should be explicit about PDF output."""
    exit_code = main(
        [
            "report",
            str(SAMPLE_SCENARIO_YAML),
            "--output",
            str(tmp_path / "generic-dairy-report.md"),
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 1
    assert captured.out == ""
    assert "must end with .pdf" in captured.err


def test_cli_report_can_render_pdf_with_quarto_when_available(tmp_path, capsys):
    """Smoke-test the real Quarto render path when Quarto is installed."""
    if shutil.which("quarto") is None:
        pytest.skip("quarto executable is not installed")

    output_path = tmp_path / "generic-dairy-report.pdf"

    exit_code = main(
        [
            "report",
            str(SAMPLE_SCENARIO_YAML),
            "--output",
            str(output_path),
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 0, captured.err
    assert captured.err == ""
    assert output_path.with_suffix(".md").exists()
    assert output_path.exists()
    assert output_path.stat().st_size > 0
