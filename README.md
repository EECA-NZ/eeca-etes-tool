# EECA ETES Calculator

This repository will contain a Python screening model for electro-thermal
energy storage (ETES) opportunities in New Zealand process heat applications.

The project is currently at stub stage. The initial implementation goal is a
small deterministic demo calculation that can load a clean heat-demand profile,
apply a simple ETES storage model, and report basic feasibility metrics before
any AI-assisted ingestion or report-generation workflow is added.

## Product Direction

Reference material in the local `resources/` directory points to three core
needs:

- site-specific assessment using process heat demand, non-ETES electrical
  demand, tariffs, network constraints, storage costs, and storage performance;
- comparison with alternatives such as direct electric boilers, heat pumps,
  battery-backed electrification, and network upgrades;
- a public, reproducible model where AI may help with messy input preparation
  and explanation, but physics, dispatch, validation, and economics remain
  deterministic and tested.

Raw resource files are not intended for the first commit. They may contain large
or private source material, so `resources/` is ignored. Curated, public sample
data should be added separately once it has been checked.

## Initial Package

The importable package is:

```python
import eeca_etes_calculator
```

There is no modelling API yet. The current package only exposes the project
version so the repository can be linted, tested, and committed as a clean stub.

## Development Setup

This project targets Python 3.12.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements-dev.txt
```

## Quality Checks

Run the project checks from an activated `.venv`:

```bash
isort .
black .
pylint .
pytest
```

Before finalizing a code change, the check-only formatters must also pass:

```bash
isort --check-only .
black --check .
```
