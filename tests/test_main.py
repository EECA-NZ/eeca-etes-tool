"""Smoke tests for the ETES calculator package."""

import eeca_etes_calculator


def test_package_imports():
    """The package should be importable."""
    assert eeca_etes_calculator.__version__ == "0.1.0"
