"""Tests for explicit project-vs-base scenario runs."""

from dataclasses import replace
from datetime import time
from pathlib import Path

import pytest

from eeca_etes_calculator.economics import AnnualCostAssumptions
from eeca_etes_calculator.scenario import (
    ANNUAL_PROFILE_BASIS,
    GREEDY_CHARGE_THEN_DISCHARGE_STRATEGY,
    TOU_CHARGE_THEN_DISCHARGE_STRATEGY,
    DirectElectricFailover,
    DirectElectricHeatBaseCase,
    EtesDispatchStrategy,
    EtesProjectScenario,
    ProjectScenarioConfig,
    ScenarioAnalysis,
    ScenarioError,
    load_project_scenario_config,
    run_project_scenario,
)
from eeca_etes_calculator.simulation import EtesStoreConfig
from eeca_etes_calculator.tariff import EnergyTariff, TariffRatePeriod

SAMPLE_PROFILE_CSV = (
    Path(__file__).resolve().parents[1]
    / "sample_data"
    / "generic_dairy_heat_demand_profile.csv"
)
SAMPLE_SCENARIO_YAML = (
    Path(__file__).resolve().parents[1]
    / "sample_data"
    / "generic_dairy_etes_scenario.yaml"
)


def test_run_project_scenario_returns_incremental_annual_costs(tmp_path):
    """Scenario results should compare project economics against the base case."""
    demand_profile_path = _write_profile(
        tmp_path,
        "timestamp,heat_kw:steam:medium=steam:temp_c=220\n"
        "2026-01-01T00:00:00+13:00,5\n"
        "2026-01-01T01:00:00+13:00,5\n",
    )
    config = _scenario_config(demand_profile_path)

    result = run_project_scenario(config)

    assert result.config.name == "Tiny ETES screen"
    assert result.base_case.heat_demand_kwh == 10
    assert result.base_case.economics.electricity_input_kwh == 10
    assert result.base_case.economics.costs.total_nzd == pytest.approx(17.05)
    assert result.project.economics.electricity_input_kwh == pytest.approx(22.666667)
    assert result.project.economics.costs.total_nzd == pytest.approx(244.733333)
    assert result.incremental.costs.total_nzd == pytest.approx(227.683333)
    assert result.incremental.costs.electricity_nzd == pytest.approx(2.533333)
    assert result.incremental.electricity_input_kwh == pytest.approx(12.666667)
    assert result.incremental.heat_supplied_kwh == 0


def test_run_project_scenario_runs_against_committed_sample():
    """The committed sample should work through the scenario runner."""
    config = ProjectScenarioConfig(
        name="Generic dairy ETES screen",
        demand_profile_path=SAMPLE_PROFILE_CSV,
        tariffs=(_flat_tariff("site_tou", "Flat site tariff", 0.12, 0.06),),
        analysis=ScenarioAnalysis(
            period_years=20,
            discount_rate=0.07,
            profile_basis=ANNUAL_PROFILE_BASIS,
        ),
        base_case=DirectElectricHeatBaseCase(
            name="Direct electric heat",
            heat_stream_ids=("steam", "hot_water"),
            thermal_efficiency=1,
            economics=AnnualCostAssumptions(
                capex_nzd=0,
                asset_life_years=20,
                tariff_id="site_tou",
            ),
        ),
        project=EtesProjectScenario(
            name="ETES",
            heat_stream_ids=("steam", "hot_water"),
            dispatch_strategy=EtesDispatchStrategy(
                name=GREEDY_CHARGE_THEN_DISCHARGE_STRATEGY
            ),
            store=EtesStoreConfig(
                storage_capacity_kwh=300_000,
                charge_power_kw_e=100_000,
                discharge_power_kw_th=110_000,
                round_trip_efficiency=0.86,
                standing_loss_fraction_per_hour=0.0004,
            ),
            economics=AnnualCostAssumptions(
                capex_nzd=20_000_000,
                asset_life_years=20,
                tariff_id="site_tou",
            ),
            failover=_direct_electric_failover(asset_life_years=20),
        ),
    )

    result = run_project_scenario(config)

    assert result.base_case.heat_demand_kwh == pytest.approx(373_720_856)
    assert result.project.simulation.summary.timestep_count == 8760
    assert result.project.economics.heat_supplied_kwh == pytest.approx(
        result.base_case.heat_demand_kwh
    )
    assert result.project.economics.failover.heat_supplied_kwh > 0


def test_load_project_scenario_config_runs_committed_sample():
    """Scenario YAML should load and run against the committed sample data."""
    config = load_project_scenario_config(SAMPLE_SCENARIO_YAML)

    result = run_project_scenario(config)

    assert config.name == "Generic dairy ETES screen"
    assert config.demand_profile_path == SAMPLE_PROFILE_CSV
    assert config.tariffs[0].tariff_id == "site_tou"
    assert config.analysis.discount_rate == 0.07
    assert config.project.dispatch_strategy.name == TOU_CHARGE_THEN_DISCHARGE_STRATEGY
    assert config.project.dispatch_strategy.charge_rate_names == (
        "summer_night",
        "winter_night",
    )
    assert config.project.store.storage_capacity_kwh == 500_000
    assert config.project.store.charge_power_kw_e == 240_000
    assert config.project.store.discharge_power_kw_th == 240_000
    assert config.project.economics.capex_nzd == 40_000_000
    assert result.project.simulation.summary.timestep_count == 8760
    assert result.project.economics.heat_supplied_kwh == pytest.approx(
        result.base_case.heat_demand_kwh
    )
    assert result.project.economics.costs.electricity_nzd > 0


def test_load_project_scenario_config_resolves_profile_relative_to_yaml(tmp_path):
    """Relative demand-profile paths should resolve from the YAML file location."""
    demand_profile_path = _write_profile(
        tmp_path,
        "timestamp,heat_kw:steam:medium=steam:temp_c=220\n"
        "2026-01-01T00:00:00+13:00,5\n"
        "2026-01-01T01:00:00+13:00,5\n",
    )
    scenario_path = tmp_path / "scenario.yaml"
    scenario_path.write_text(_scenario_yaml("profile.csv"), encoding="utf-8")

    config = load_project_scenario_config(scenario_path)
    result = run_project_scenario(config)

    assert config.demand_profile_path == demand_profile_path
    assert result.base_case.heat_demand_kwh == 10


def test_load_project_scenario_config_rejects_unknown_fields(tmp_path):
    """Scenario YAML should reject fields outside the explicit contract."""
    scenario_path = tmp_path / "scenario.yaml"
    scenario_path.write_text(
        _scenario_yaml("profile.csv").replace(
            "name: Tiny ETES screen\n",
            "name: Tiny ETES screen\nnotes: not part of the contract\n",
        ),
        encoding="utf-8",
    )

    with pytest.raises(ScenarioError, match="unknown field"):
        load_project_scenario_config(scenario_path)


@pytest.mark.parametrize(
    ("old_text", "new_text", "match"),
    (
        (
            "technology: direct_electric_heat",
            "technology: gas_boiler",
            "scenario.base_case.technology",
        ),
        (
            "technology: etes",
            "technology: battery",
            "scenario.project.technology",
        ),
        (
            "    technology: direct_electric_heat",
            "    technology: gas_boiler",
            "scenario.project.failover.technology",
        ),
    ),
)
def test_load_project_scenario_config_rejects_unexpected_technology(
    tmp_path, old_text, new_text, match
):
    """Scenario YAML technology fields should identify the supported case shape."""
    scenario_path = tmp_path / "scenario.yaml"
    scenario_text = _scenario_yaml("profile.csv").replace(old_text, new_text, 1)
    scenario_path.write_text(scenario_text, encoding="utf-8")

    with pytest.raises(ScenarioError, match=match):
        load_project_scenario_config(scenario_path)


def test_load_project_scenario_config_rejects_missing_explicit_inputs(tmp_path):
    """Scenario YAML should require every current economic input."""
    scenario_path = tmp_path / "scenario.yaml"
    scenario_path.write_text(
        _scenario_yaml("profile.csv").replace("    fixed_om_nzd_per_year: 5\n", ""),
        encoding="utf-8",
    )

    with pytest.raises(ScenarioError, match="missing required field"):
        load_project_scenario_config(scenario_path)


def test_load_project_scenario_config_rejects_short_asset_life(tmp_path):
    """Asset lives should cover the comparison period until replacements exist."""
    scenario_path = tmp_path / "scenario.yaml"
    scenario_path.write_text(
        _scenario_yaml("profile.csv").replace(
            "    asset_life_years: 10\n", "    asset_life_years: 9\n", 1
        ),
        encoding="utf-8",
    )

    with pytest.raises(ScenarioError, match="replacement modelling"):
        load_project_scenario_config(scenario_path)


def test_load_project_scenario_config_rejects_unknown_dispatch_strategy(tmp_path):
    """Scenario YAML should make the supported ETES strategy explicit."""
    scenario_path = tmp_path / "scenario.yaml"
    scenario_path.write_text(
        _scenario_yaml("profile.csv").replace(
            TOU_CHARGE_THEN_DISCHARGE_STRATEGY,
            "tariff_optimised",
        ),
        encoding="utf-8",
    )

    with pytest.raises(ScenarioError, match="dispatch_strategy"):
        load_project_scenario_config(scenario_path)


def test_load_project_scenario_config_rejects_unknown_charge_rate_name(tmp_path):
    """TOU strategy charge rates should refer to project import tariff rates."""
    scenario_path = tmp_path / "scenario.yaml"
    scenario_path.write_text(
        _scenario_yaml("profile.csv").replace("all_day_import", "missing_rate", 1),
        encoding="utf-8",
    )

    with pytest.raises(ScenarioError, match="unknown import tariff rate"):
        load_project_scenario_config(scenario_path)


def test_run_project_scenario_tou_strategy_only_charges_in_named_rates(tmp_path):
    """TOU dispatch should block ETES charging outside selected tariff rates."""
    demand_profile_path = _write_profile(
        tmp_path,
        "timestamp,heat_kw:steam:medium=steam:temp_c=220\n"
        "2026-01-01T00:00:00+13:00,0\n"
        "2026-01-01T01:00:00+13:00,20\n",
    )
    config = _scenario_config(
        demand_profile_path,
        dispatch_strategy=EtesDispatchStrategy(
            name=TOU_CHARGE_THEN_DISCHARGE_STRATEGY,
            charge_rate_names=("night",),
        ),
        tariffs=(_day_night_tariff(),),
    )

    result = run_project_scenario(config)

    assert result.project.simulation.timesteps[0].energy.electricity_input_kwh == 12
    assert result.project.simulation.timesteps[1].energy.electricity_input_kwh == 0
    assert result.project.economics.etes.heat_supplied_kwh == 8
    assert result.project.economics.failover.heat_supplied_kwh == 12
    assert result.project.economics.heat_supplied_kwh == 20
    assert result.project.economics.costs.electricity_nzd == pytest.approx(4.8)
    assert result.incremental.costs.electricity_nzd == pytest.approx(-1.2)


def test_load_project_scenario_config_rejects_unknown_tariff_reference(tmp_path):
    """Scenario case economics should reference a declared tariff."""
    scenario_path = tmp_path / "scenario.yaml"
    scenario_path.write_text(
        _scenario_yaml("profile.csv").replace(
            "tariff_id: site_tou",
            "tariff_id: missing_tariff",
            1,
        ),
        encoding="utf-8",
    )

    with pytest.raises(ScenarioError, match="unknown tariff"):
        load_project_scenario_config(scenario_path)


def test_load_project_scenario_config_rejects_repeated_heat_stream_ids(tmp_path):
    """Scenario YAML heat stream lists should not duplicate demand streams."""
    scenario_path = tmp_path / "scenario.yaml"
    scenario_path.write_text(
        _scenario_yaml("profile.csv").replace(
            "    - steam\n  thermal_efficiency",
            "    - steam\n    - steam\n  thermal_efficiency",
            1,
        ),
        encoding="utf-8",
    )

    with pytest.raises(ScenarioError, match="cannot contain repeats"):
        load_project_scenario_config(scenario_path)


def test_run_project_scenario_requires_comparable_heat_streams(tmp_path):
    """Base and project cases should compare the same heat service."""
    demand_profile_path = _write_profile(
        tmp_path,
        "timestamp,"
        "heat_kw:steam:medium=steam:temp_c=220,"
        "heat_kw:hot_water:medium=hot_water:temp_c=80\n"
        "2026-01-01T00:00:00+13:00,5,3\n",
    )
    config = _scenario_config(
        demand_profile_path,
        base_heat_stream_ids=("steam",),
        project_heat_stream_ids=("hot_water",),
    )

    with pytest.raises(ScenarioError, match="same heat_stream_ids"):
        run_project_scenario(config)


def test_run_project_scenario_rejects_unknown_heat_stream(tmp_path):
    """Scenario heat stream IDs should be present in the demand profile."""
    demand_profile_path = _write_profile(
        tmp_path,
        "timestamp,heat_kw:steam:medium=steam:temp_c=220\n"
        "2026-01-01T00:00:00+13:00,5\n",
    )
    config = _scenario_config(demand_profile_path, base_heat_stream_ids=("hot_water",))

    with pytest.raises(ScenarioError, match="hot_water"):
        run_project_scenario(config)


def test_run_project_scenario_rejects_invalid_base_efficiency(tmp_path):
    """Base-case thermal efficiency should be finite and positive."""
    demand_profile_path = _write_profile(
        tmp_path,
        "timestamp,heat_kw:steam:medium=steam:temp_c=220\n"
        "2026-01-01T00:00:00+13:00,5\n",
    )
    config = _scenario_config(demand_profile_path)
    config = replace(
        config,
        base_case=replace(config.base_case, thermal_efficiency=0),
    )

    with pytest.raises(ScenarioError, match="thermal_efficiency"):
        run_project_scenario(config)


def _scenario_config(
    demand_profile_path: Path,
    base_heat_stream_ids: tuple[str, ...] | None = ("steam",),
    project_heat_stream_ids: tuple[str, ...] | None = ("steam",),
    dispatch_strategy: EtesDispatchStrategy | None = None,
    tariffs: tuple[EnergyTariff, ...] | None = None,
) -> ProjectScenarioConfig:
    return ProjectScenarioConfig(
        name="Tiny ETES screen",
        demand_profile_path=demand_profile_path,
        tariffs=tariffs or _test_tariffs(),
        analysis=ScenarioAnalysis(
            period_years=10,
            discount_rate=0,
            profile_basis=ANNUAL_PROFILE_BASIS,
        ),
        base_case=DirectElectricHeatBaseCase(
            name="Direct electric heat",
            heat_stream_ids=base_heat_stream_ids,
            thermal_efficiency=1,
            economics=AnnualCostAssumptions(
                capex_nzd=100,
                asset_life_years=10,
                tariff_id="site_tou",
                fixed_om_nzd_per_year=5,
                variable_om_nzd_per_kwh_th=0.005,
            ),
        ),
        project=EtesProjectScenario(
            name="ETES",
            heat_stream_ids=project_heat_stream_ids,
            dispatch_strategy=dispatch_strategy
            or EtesDispatchStrategy(name=GREEDY_CHARGE_THEN_DISCHARGE_STRATEGY),
            store=EtesStoreConfig(
                storage_capacity_kwh=12,
                charge_power_kw_e=12,
                discharge_power_kw_th=8,
                round_trip_efficiency=0.75,
                standing_loss_fraction_per_hour=0,
            ),
            economics=AnnualCostAssumptions(
                capex_nzd=2_000,
                asset_life_years=10,
                tariff_id="site_tou",
                fixed_om_nzd_per_year=40,
                variable_om_nzd_per_kwh_th=0.02,
            ),
            failover=_direct_electric_failover(),
        ),
    )


def _write_profile(tmp_path: Path, csv_text: str) -> Path:
    demand_profile_path = tmp_path / "profile.csv"
    demand_profile_path.write_text(csv_text, encoding="utf-8")
    return demand_profile_path


def _scenario_yaml(demand_profile: str) -> str:
    return f"""name: Tiny ETES screen
demand_profile: {demand_profile}

tariffs:
  items:
    - id: site_tou
      name: Site flat test tariff
      import_rates:
        - name: all_day_import
          months: [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12]
          start_time: "00:00"
          end_time: "00:00"
          price_nzd_per_kwh: 0.20
      export_rates:
        - name: all_day_export
          months: [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12]
          start_time: "00:00"
          end_time: "00:00"
          price_nzd_per_kwh: 0.08

analysis:
  period_years: 10
  discount_rate: 0.0
  profile_basis: annual

base_case:
  name: Direct electric heat
  technology: direct_electric_heat
  heat_stream_ids:
    - steam
  thermal_efficiency: 1.0
  economics:
    capex_nzd: 100
    asset_life_years: 10
    tariff_id: site_tou
    fixed_om_nzd_per_year: 5
    variable_om_nzd_per_kwh_th: 0.005

project:
  name: ETES
  technology: etes
  heat_stream_ids:
    - steam
  dispatch_strategy:
    name: tou_charge_then_discharge
    charge_rate_names:
      - all_day_import
  store:
    storage_capacity_kwh: 12
    charge_power_kw_e: 12
    discharge_power_kw_th: 8
    round_trip_efficiency: 0.75
    standing_loss_fraction_per_hour: 0.0
    initial_soc_kwh: 0
  economics:
    capex_nzd: 2000
    asset_life_years: 10
    tariff_id: site_tou
    fixed_om_nzd_per_year: 40
    variable_om_nzd_per_kwh_th: 0.02
  failover:
    technology: direct_electric_heat
    thermal_efficiency: 1.0
    economics:
      capex_nzd: 0
      asset_life_years: 10
      tariff_id: site_tou
      fixed_om_nzd_per_year: 0
      variable_om_nzd_per_kwh_th: 0
"""


def _test_tariffs() -> tuple[EnergyTariff, ...]:
    return (_flat_tariff("site_tou", "Site flat test tariff", 0.20, 0.08),)


def _direct_electric_failover(asset_life_years: int = 10) -> DirectElectricFailover:
    return DirectElectricFailover(
        thermal_efficiency=1,
        economics=AnnualCostAssumptions(
            capex_nzd=0,
            asset_life_years=asset_life_years,
            tariff_id="site_tou",
        ),
    )


def _day_night_tariff() -> EnergyTariff:
    return EnergyTariff(
        tariff_id="site_tou",
        name="Day night test tariff",
        import_rates=(
            TariffRatePeriod(
                name="night",
                months=tuple(range(1, 13)),
                start_time=time(0, 0),
                end_time=time(1, 0),
                price_nzd_per_kwh=0.10,
            ),
            TariffRatePeriod(
                name="day",
                months=tuple(range(1, 13)),
                start_time=time(1, 0),
                end_time=time(0, 0),
                price_nzd_per_kwh=0.30,
            ),
        ),
        export_rates=(
            TariffRatePeriod(
                name="all_day_export",
                months=tuple(range(1, 13)),
                start_time=time(0, 0),
                end_time=time(0, 0),
                price_nzd_per_kwh=0.08,
            ),
        ),
    )


def _flat_tariff(
    tariff_id: str,
    name: str,
    import_price_nzd_per_kwh: float,
    export_price_nzd_per_kwh: float,
) -> EnergyTariff:
    months = tuple(range(1, 13))
    return EnergyTariff(
        tariff_id=tariff_id,
        name=name,
        import_rates=(
            TariffRatePeriod(
                name="all_day_import",
                months=months,
                start_time=time(0, 0),
                end_time=time(0, 0),
                price_nzd_per_kwh=import_price_nzd_per_kwh,
            ),
        ),
        export_rates=(
            TariffRatePeriod(
                name="all_day_export",
                months=months,
                start_time=time(0, 0),
                end_time=time(0, 0),
                price_nzd_per_kwh=export_price_nzd_per_kwh,
            ),
        ),
    )
