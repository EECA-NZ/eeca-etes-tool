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

There is no modelling API yet. The current package exposes the project version
and a clean input contract that the first demo calculation will build on.

## Clean CSV Input Contract

The first deterministic workflow expects a canonical CSV file with one row per
timestep. This is intentionally a clean contract, not a messy input-ingestion
interface.

Required columns:

| Column | Description |
| --- | --- |
| `timestamp` | ISO 8601 timestamp with UTC offset, for example `2026-01-01T00:00:00+13:00`. |
| `heat_kw:<stream_id>:medium=<medium>:temp_c=<temperature>[:pressure_bar_g=<pressure>]` | Heat demand for one process heat stream, in kW. At least one heat stream column is required. |

Optional columns:

| Column | Description |
| --- | --- |
| `heat_kw_total` | Total process heat demand for the timestep, in kW. If supplied, it must equal the sum of heat stream columns. |
| `site_electricity_kw` | Non-ETES site electricity demand for the timestep, in kW. |

Example headers for the current generic dairy workbook:

```text
timestamp
heat_kw_total
heat_kw:steam:medium=steam:temp_c=220
heat_kw:hot_water:medium=hot_water:temp_c=80
site_electricity_kw
```

If pressure is known, include it in the stream column:

```text
heat_kw:steam:medium=steam:temp_c=220:pressure_bar_g=10
```

Validation is strict:

- column names must match the contract;
- timestamps must include a UTC offset so daylight-saving handling is explicit;
- numeric demand values must be finite and non-negative;
- heat stream IDs and `medium` values must use lowercase letters, numbers,
  underscores, or hyphens;
- heat stream metadata must include `medium` and `temp_c`;
- optional `pressure_bar_g` must be finite and non-negative;
- `heat_kw_total`, when supplied, must equal the sum of heat stream columns.

The parser is available as:

```python
from eeca_etes_calculator.input_contract import read_demand_profile_csv
```

A curated sample converted from the generic dairy workbook is available at
`sample_data/generic_dairy_heat_demand_profile.csv`. The workbook source row for
midnight appeared after 31 December 23:00, so the committed CSV has been sorted
chronologically. The source workbook also had two dash rows on 4 July 2026;
these stream values have been linearly interpolated. `heat_kw_total` is computed
from the stream columns because the workbook's total column has small rounding
differences from the stream sum.

## Deterministic Demo Calculation

The first simulation API is a deliberately simple ETES storage model. For each
timestep it:

1. applies standing losses to the current state of charge;
2. charges the store up to charge power and remaining storage capacity;
3. discharges to meet heat demand up to discharge power and available stored
   heat.

Timestep durations are inferred from local wall-clock timestamp intervals. This
keeps hourly site profiles hourly across daylight-saving offset changes.

```python
from pathlib import Path

from eeca_etes_calculator.input_contract import read_demand_profile_csv
from eeca_etes_calculator.simulation import EtesStoreConfig, simulate_etes_store

with Path("sample_data/generic_dairy_heat_demand_profile.csv").open(
    encoding="utf-8"
) as csv_file:
    profile = read_demand_profile_csv(csv_file)

result = simulate_etes_store(
    profile,
    EtesStoreConfig(
        storage_capacity_kwh=250_000,
        charge_power_kw_e=120_000,
        discharge_power_kw_th=120_000,
        round_trip_efficiency=0.85,
        standing_loss_fraction_per_hour=0.0005,
    ),
)

print(result.summary.energy.supplied_heat_kwh)
print(result.summary.energy.unmet_heat_kwh)
print(result.summary.final_soc_kwh)
```

This is a baseline engineering calculation, not yet an optimisation. The next
layer should add tariff-aware dispatch and economic metrics using these
deterministic energy outputs.

## Annual Economics

The first economics API applies simple annual cost assumptions to deterministic
simulation outputs:

- annualised capex using a capital recovery factor;
- electricity energy cost calculated externally from a tariff and passed in;
- fixed annual O&M;
- variable O&M per supplied thermal kWh;
- levelised cost per supplied thermal kWh or MWh.

```python
from eeca_etes_calculator.economics import (
    AnnualCostAssumptions,
    calculate_annual_economics,
)

economics = calculate_annual_economics(
    result,
    AnnualCostAssumptions(
        capex_nzd=20_000_000,
        asset_life_years=20,
        tariff_id="site_tou",
        fixed_om_nzd_per_year=250_000,
        variable_om_nzd_per_kwh_th=0.002,
    ),
    discount_rate=0.07,
    electricity_cost_nzd=5_000_000,
)

print(economics.costs.total_nzd)
print(economics.levelised_cost_nzd_per_mwh_th)
```

The scenario runner calculates `electricity_cost_nzd` from the declared tariff.
Demand charges, network upgrade costs, and dispatch optimisation are still out
of scope for this baseline.

## Scenario Runner

The scenario runner is the orchestration layer used by the CLI. It
loads an explicit YAML scenario file, loads the referenced demand profile,
evaluates an explicit base case, evaluates an explicit ETES project case, and
returns incremental project-minus-base results.

```python
from eeca_etes_calculator.scenario import (
    load_project_scenario_config,
    run_project_scenario,
)

scenario = load_project_scenario_config("sample_data/generic_dairy_etes_scenario.yaml")
result = run_project_scenario(scenario)
print(result.incremental.costs.total_nzd)
print(result.incremental.electricity_input_kwh)
```

The same scenario can be run from an installed virtualenv:

```bash
etes-calc run sample_data/generic_dairy_etes_scenario.yaml
```

For a fuller PDF report rendered through Quarto:

```bash
etes-calc report sample_data/generic_dairy_etes_scenario.yaml --output reports/generic_dairy.pdf
```

The command writes a sidecar Markdown file with the same stem as the PDF, then
uses `quarto render` to produce the PDF. The report includes an executive
summary, headline comparison metrics, cost breakdowns, project component costs,
heat supply split, electricity input split, and ETES store and dispatch
assumptions.
PDF rendering requires the `quarto` executable and a local Quarto-compatible PDF
engine.

The base case and project must target the same heat streams. Absolute base and
project costs are returned for auditability, but decision metrics should use the
incremental result.

Demand profile paths in scenario YAML are resolved relative to the YAML file.
The committed example is available at `sample_data/generic_dairy_etes_scenario.yaml`
and is shaped like this:

```yaml
name: Generic dairy ETES screen
demand_profile: generic_dairy_heat_demand_profile.csv

tariffs:
  file: generic_dairy_site_tariffs.yaml

analysis:
  period_years: 20
  discount_rate: 0.07
  profile_basis: annual

base_case:
  name: Direct electric heat
  technology: direct_electric_heat
  heat_stream_ids:
    - steam
    - hot_water
  thermal_efficiency: 1.0
  economics:
    capex_nzd: 0
    asset_life_years: 20
    tariff_id: site_tou
    fixed_om_nzd_per_year: 0
    variable_om_nzd_per_kwh_th: 0

project:
  name: ETES
  technology: etes
  heat_stream_ids:
    - steam
    - hot_water
  dispatch_strategy:
    name: tou_charge_then_discharge
    charge_rate_names:
      - summer_night
      - winter_night
  store:
    storage_capacity_kwh: 500000
    charge_power_kw_e: 240000
    discharge_power_kw_th: 240000
    round_trip_efficiency: 0.85
    standing_loss_fraction_per_hour: 0.0005
    initial_soc_kwh: 0
  economics:
    capex_nzd: 40000000
    asset_life_years: 20
    tariff_id: site_tou
    fixed_om_nzd_per_year: 500000
    variable_om_nzd_per_kwh_th: 0.002
  failover:
    technology: direct_electric_heat
    thermal_efficiency: 1.0
    economics:
      capex_nzd: 0
      asset_life_years: 20
      tariff_id: site_tou
      fixed_om_nzd_per_year: 0
      variable_om_nzd_per_kwh_th: 0
```

Tariffs can be embedded under `tariffs.items` or loaded from a separate YAML
file using `tariffs.file`. A tariff file is shaped like this; the snippet is
abbreviated, and every timestamp modelled must match exactly one import and one
export rate:

```yaml
tariffs:
  - id: site_tou
    name: Site electricity time-of-use tariff
    import_rates:
      - name: summer_day
        months: [1, 2, 3, 10, 11, 12]
        start_time: "07:00"
        end_time: "23:00"
        price_nzd_per_kwh: 0.18
      - name: summer_night
        months: [1, 2, 3, 10, 11, 12]
        start_time: "23:00"
        end_time: "07:00"
        price_nzd_per_kwh: 0.10
    export_rates:
      - name: summer_export
        months: [1, 2, 3, 10, 11, 12]
        start_time: "00:00"
        end_time: "00:00"
        price_nzd_per_kwh: 0.07
```

Rate periods match on the local timestamp month and time of day. `start_time` is
inclusive and `end_time` is exclusive; if both are equal, the period applies all
day. Import rates are used by the current direct-electric and ETES calculations.
Export rates are parsed and validated now so a battery storage comparison can
model exported electricity later.

The YAML contract is intentionally strict: unknown fields are rejected, and all
current analysis, tariff, project, base-case, store, dispatch, and economic
inputs must be named explicitly. Two deterministic ETES dispatch strategies are
currently supported. `greedy_charge_then_discharge` charges whenever storage
capacity and charge power allow, then discharges to meet demand. The
`tou_charge_then_discharge` strategy only charges during named import tariff
rates in `charge_rate_names`, then discharges whenever heat demand exists and
stored heat is available.
The project case also requires explicit direct-electric failover so project
economics compare the same heat service as the base case. ETES-supplied heat and
failover-supplied heat are reported separately, while project totals include
both.
Asset lives must currently be at least as long as `analysis.period_years`;
shorter-lived assets will require explicit replacement modelling.

## Development Setup

This project targets Python 3.12.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements-dev.txt
python -m pip install --editable .
etes-calc run sample_data/generic_dairy_etes_scenario.yaml
etes-calc report sample_data/generic_dairy_etes_scenario.yaml --output reports/generic_dairy.pdf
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

The GitHub Actions CI workflow runs the same check-only formatting, linting,
YAML linting, and unit-test gate in a Python 3.12 virtual environment. Report
rendering is covered with a mocked Quarto subprocess in CI; the real PDF smoke
test runs automatically in local environments where `quarto` is installed.
