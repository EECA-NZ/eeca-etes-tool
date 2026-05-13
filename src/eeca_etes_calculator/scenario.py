"""Project-vs-base scenario runner for ETES screening."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from importlib import import_module
from pathlib import Path
from typing import Sequence

from eeca_etes_calculator.economics import (
    AnnualCostAssumptions,
    AnnualCostBreakdown,
    AnnualEconomicsResult,
    calculate_annual_costs,
    calculate_annual_economics,
)
from eeca_etes_calculator.input_contract import DemandProfile, read_demand_profile_csv
from eeca_etes_calculator.simulation import (
    EtesStoreConfig,
    SimulationError,
    SimulationResult,
    infer_timestep_durations,
    resolve_heat_stream_ids,
    simulate_etes_store,
)
from eeca_etes_calculator.tariff import (
    EnergyTariff,
    TariffError,
    TimedEnergy,
    calculate_import_charge_nzd,
    validate_tariff,
)

ANNUAL_PROFILE_BASIS = "annual"
DIRECT_ELECTRIC_HEAT_TECHNOLOGY = "direct_electric_heat"
ETES_TECHNOLOGY = "etes"
GREEDY_CHARGE_THEN_DISCHARGE_STRATEGY = "greedy_charge_then_discharge"
TOU_CHARGE_THEN_DISCHARGE_STRATEGY = "tou_charge_then_discharge"


class ScenarioError(ValueError):
    """Raised when an explicit project scenario cannot be evaluated."""


@dataclass(frozen=True, slots=True)
class ScenarioAnalysis:
    """Comparison-level analysis settings shared by all cases."""

    period_years: int
    discount_rate: float
    profile_basis: str


@dataclass(frozen=True, slots=True)
class DirectElectricHeatBaseCase:
    """Explicit direct-electric heat base case."""

    name: str
    technology: str
    heat_stream_ids: tuple[str, ...] | None
    thermal_efficiency: float
    economics: AnnualCostAssumptions


@dataclass(frozen=True, slots=True)
class EtesDispatchStrategy:
    """Named ETES operating strategy."""

    name: str
    charge_rate_names: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class DirectElectricFailover:
    """Explicit direct-electric heat failover for unmet ETES heat."""

    technology: str
    thermal_efficiency: float
    economics: AnnualCostAssumptions


@dataclass(frozen=True, slots=True)
class EtesProjectScenario:
    """Explicit ETES project scenario."""

    name: str
    technology: str
    heat_stream_ids: tuple[str, ...] | None
    dispatch_strategy: EtesDispatchStrategy
    store: EtesStoreConfig
    economics: AnnualCostAssumptions
    failover: DirectElectricFailover


@dataclass(frozen=True, slots=True)
class ProjectScenarioConfig:
    """Complete explicit project-vs-base scenario configuration."""

    name: str
    demand_profile_path: Path
    tariffs: tuple[EnergyTariff, ...]
    analysis: ScenarioAnalysis
    base_case: DirectElectricHeatBaseCase
    project: EtesProjectScenario


@dataclass(frozen=True, slots=True)
class BaseCaseResult:
    """Evaluated base-case heat supply and economics."""

    config: DirectElectricHeatBaseCase
    heat_stream_ids: tuple[str, ...]
    heat_demand_kwh: float
    economics: AnnualEconomicsResult


@dataclass(frozen=True, slots=True)
class ProjectCaseEconomics:
    """Combined ETES and failover project economics."""

    etes: AnnualEconomicsResult
    failover: AnnualEconomicsResult
    costs: AnnualCostBreakdown
    heat_supplied_kwh: float
    electricity_input_kwh: float
    unserved_heat_kwh: float


@dataclass(frozen=True, slots=True)
class _ProjectTariffs:
    etes: EnergyTariff
    failover: EnergyTariff


@dataclass(frozen=True, slots=True)
class ProjectCaseResult:
    """Evaluated ETES project heat supply and economics."""

    config: EtesProjectScenario
    simulation: SimulationResult
    economics: ProjectCaseEconomics


@dataclass(frozen=True, slots=True)
class IncrementalScenarioResult:
    """Project-minus-base incremental annual scenario results."""

    costs: AnnualCostBreakdown
    electricity_input_kwh: float
    heat_supplied_kwh: float
    project_unmet_heat_kwh: float


@dataclass(frozen=True, slots=True)
class ProjectScenarioResult:
    """Complete project-vs-base scenario result."""

    config: ProjectScenarioConfig
    demand_profile: DemandProfile
    base_case: BaseCaseResult
    project: ProjectCaseResult
    incremental: IncrementalScenarioResult


def load_project_scenario_config(path: str | Path) -> ProjectScenarioConfig:
    """Load an explicit project-vs-base scenario configuration from YAML."""
    loader = import_module("eeca_etes_calculator.scenario_yaml")
    return loader.load_project_scenario_config(path)


def validate_project_scenario_config(config: ProjectScenarioConfig) -> None:
    """Validate an explicit project-vs-base scenario configuration."""
    _validate_analysis(config.analysis)
    _validate_scenario_cases(config)


def run_project_scenario(config: ProjectScenarioConfig) -> ProjectScenarioResult:
    """Load demand data and evaluate project-minus-base annual economics."""
    validate_project_scenario_config(config)
    profile = _read_profile(config.demand_profile_path)
    base_stream_ids = _resolve_stream_ids(profile, config.base_case.heat_stream_ids)
    project_stream_ids = _resolve_stream_ids(profile, config.project.heat_stream_ids)
    _validate_comparable_streams(base_stream_ids, project_stream_ids)
    _validate_base_case(config.base_case)
    tariffs_by_id = _tariffs_by_id(config.tariffs)

    base_case = _evaluate_base_case(
        profile,
        config.base_case,
        base_stream_ids,
        config.analysis.discount_rate,
        tariffs_by_id[config.base_case.economics.tariff_id],
    )
    project = _evaluate_project(
        profile,
        config.project,
        project_stream_ids,
        config.analysis.discount_rate,
        _ProjectTariffs(
            etes=tariffs_by_id[config.project.economics.tariff_id],
            failover=tariffs_by_id[config.project.failover.economics.tariff_id],
        ),
    )
    return ProjectScenarioResult(
        config=config,
        demand_profile=profile,
        base_case=base_case,
        project=project,
        incremental=_calculate_incremental_result(base_case, project),
    )


def _read_profile(path: Path) -> DemandProfile:
    with path.open(encoding="utf-8") as csv_file:
        return read_demand_profile_csv(csv_file)


def _evaluate_base_case(
    profile: DemandProfile,
    config: DirectElectricHeatBaseCase,
    heat_stream_ids: tuple[str, ...],
    discount_rate: float,
    tariff: EnergyTariff,
) -> BaseCaseResult:
    timed_electricity = _calculate_base_case_electricity(
        profile, heat_stream_ids, config.thermal_efficiency
    )
    heat_demand_kwh = sum(
        item.energy_kwh * config.thermal_efficiency for item in timed_electricity
    )
    electricity_input_kwh = sum(item.energy_kwh for item in timed_electricity)
    electricity_cost_nzd = _calculate_import_cost(tariff, timed_electricity)
    return BaseCaseResult(
        config=config,
        heat_stream_ids=heat_stream_ids,
        heat_demand_kwh=heat_demand_kwh,
        economics=calculate_annual_costs(
            heat_supplied_kwh=heat_demand_kwh,
            electricity_input_kwh=electricity_input_kwh,
            assumptions=config.economics,
            discount_rate=discount_rate,
            electricity_cost_nzd=electricity_cost_nzd,
        ),
    )


def _evaluate_project(
    profile: DemandProfile,
    config: EtesProjectScenario,
    heat_stream_ids: tuple[str, ...],
    discount_rate: float,
    tariffs: _ProjectTariffs,
) -> ProjectCaseResult:
    simulation = simulate_etes_store(
        profile,
        config.store,
        heat_stream_ids,
        charge_allowed_by_timestep=_resolve_charge_permissions(
            profile,
            tariffs.etes,
            config.dispatch_strategy,
        ),
    )
    etes_timed_electricity = tuple(
        TimedEnergy(
            timestamp=timestep.timestamp,
            energy_kwh=timestep.energy.electricity_input_kwh,
        )
        for timestep in simulation.timesteps
    )
    etes_electricity_cost_nzd = _calculate_import_cost(
        tariffs.etes,
        etes_timed_electricity,
    )
    etes_economics = calculate_annual_economics(
        simulation,
        config.economics,
        discount_rate,
        etes_electricity_cost_nzd,
    )
    failover_timed_electricity = _calculate_failover_electricity(
        simulation,
        config.failover.thermal_efficiency,
    )
    failover_heat_supplied_kwh = simulation.summary.energy.unmet_heat_kwh
    failover_electricity_input_kwh = sum(
        item.energy_kwh for item in failover_timed_electricity
    )
    failover_economics = calculate_annual_costs(
        heat_supplied_kwh=failover_heat_supplied_kwh,
        electricity_input_kwh=failover_electricity_input_kwh,
        assumptions=config.failover.economics,
        discount_rate=discount_rate,
        electricity_cost_nzd=_calculate_import_cost(
            tariffs.failover,
            failover_timed_electricity,
        ),
    )
    return ProjectCaseResult(
        config=config,
        simulation=simulation,
        economics=ProjectCaseEconomics(
            etes=etes_economics,
            failover=failover_economics,
            costs=_sum_costs(etes_economics.costs, failover_economics.costs),
            heat_supplied_kwh=(
                etes_economics.heat_supplied_kwh + failover_economics.heat_supplied_kwh
            ),
            electricity_input_kwh=(
                etes_economics.electricity_input_kwh
                + failover_economics.electricity_input_kwh
            ),
            unserved_heat_kwh=0.0,
        ),
    )


def _calculate_incremental_result(
    base_case: BaseCaseResult,
    project: ProjectCaseResult,
) -> IncrementalScenarioResult:
    project_costs = project.economics.costs
    base_costs = base_case.economics.costs
    return IncrementalScenarioResult(
        costs=AnnualCostBreakdown(
            annualised_capex_nzd=(
                project_costs.annualised_capex_nzd - base_costs.annualised_capex_nzd
            ),
            electricity_nzd=project_costs.electricity_nzd - base_costs.electricity_nzd,
            fixed_om_nzd=project_costs.fixed_om_nzd - base_costs.fixed_om_nzd,
            variable_om_nzd=project_costs.variable_om_nzd - base_costs.variable_om_nzd,
            total_nzd=project_costs.total_nzd - base_costs.total_nzd,
        ),
        electricity_input_kwh=(
            project.economics.electricity_input_kwh
            - base_case.economics.electricity_input_kwh
        ),
        heat_supplied_kwh=(
            project.economics.heat_supplied_kwh - base_case.economics.heat_supplied_kwh
        ),
        project_unmet_heat_kwh=project.economics.unserved_heat_kwh,
    )


def _sum_costs(
    first: AnnualCostBreakdown, second: AnnualCostBreakdown
) -> AnnualCostBreakdown:
    return AnnualCostBreakdown(
        annualised_capex_nzd=(first.annualised_capex_nzd + second.annualised_capex_nzd),
        electricity_nzd=first.electricity_nzd + second.electricity_nzd,
        fixed_om_nzd=first.fixed_om_nzd + second.fixed_om_nzd,
        variable_om_nzd=first.variable_om_nzd + second.variable_om_nzd,
        total_nzd=first.total_nzd + second.total_nzd,
    )


def _calculate_failover_electricity(
    simulation: SimulationResult, thermal_efficiency: float
) -> tuple[TimedEnergy, ...]:
    return tuple(
        TimedEnergy(
            timestamp=timestep.timestamp,
            energy_kwh=timestep.energy.unmet_heat_kwh / thermal_efficiency,
        )
        for timestep in simulation.timesteps
    )


def _calculate_base_case_electricity(
    profile: DemandProfile, heat_stream_ids: Sequence[str], thermal_efficiency: float
) -> tuple[TimedEnergy, ...]:
    durations = infer_timestep_durations(profile.rows)
    return tuple(
        TimedEnergy(
            timestamp=row.timestamp,
            energy_kwh=(
                sum(row.heat_kw_by_stream[stream_id] for stream_id in heat_stream_ids)
                * duration_hours
                / thermal_efficiency
            ),
        )
        for row, duration_hours in zip(profile.rows, durations, strict=True)
    )


def _calculate_import_cost(
    tariff: EnergyTariff, timed_electricity: Sequence[TimedEnergy]
) -> float:
    try:
        return calculate_import_charge_nzd(tariff, timed_electricity)
    except TariffError as exc:
        raise ScenarioError(str(exc)) from exc


def _resolve_charge_permissions(
    profile: DemandProfile,
    tariff: EnergyTariff,
    dispatch_strategy: EtesDispatchStrategy,
) -> tuple[bool, ...] | None:
    if dispatch_strategy.name == GREEDY_CHARGE_THEN_DISCHARGE_STRATEGY:
        return None

    charge_rate_names = set(dispatch_strategy.charge_rate_names)
    try:
        return tuple(
            tariff.import_rate_at(row.timestamp).name in charge_rate_names
            for row in profile.rows
        )
    except TariffError as exc:
        raise ScenarioError(str(exc)) from exc


def _resolve_stream_ids(
    profile: DemandProfile, heat_stream_ids: tuple[str, ...] | None
) -> tuple[str, ...]:
    try:
        return resolve_heat_stream_ids(profile, heat_stream_ids)
    except SimulationError as exc:
        raise ScenarioError(str(exc)) from exc


def _validate_comparable_streams(
    base_stream_ids: tuple[str, ...], project_stream_ids: tuple[str, ...]
) -> None:
    if base_stream_ids != project_stream_ids:
        raise ScenarioError(
            "base_case and project must use the same heat_stream_ids for "
            "incremental economics."
        )


def _validate_base_case(config: DirectElectricHeatBaseCase) -> None:
    _validate_positive_efficiency(config.thermal_efficiency, "thermal_efficiency")


def _validate_positive_efficiency(value: float, field_name: str) -> None:
    if not math.isfinite(value) or value <= 0:
        raise ScenarioError(f"{field_name} must be finite and greater than 0.")


def _validate_analysis(config: ScenarioAnalysis) -> None:
    if not isinstance(config.period_years, int) or config.period_years <= 0:
        raise ScenarioError("analysis.period_years must be a positive integer.")
    if not math.isfinite(config.discount_rate) or config.discount_rate < 0:
        raise ScenarioError("analysis.discount_rate must be finite and non-negative.")
    if config.profile_basis != ANNUAL_PROFILE_BASIS:
        raise ScenarioError(f"analysis.profile_basis must be '{ANNUAL_PROFILE_BASIS}'.")


def _validate_scenario_cases(config: ProjectScenarioConfig) -> None:
    tariffs_by_id = _tariffs_by_id(config.tariffs)
    _validate_technology(
        config.base_case.technology,
        DIRECT_ELECTRIC_HEAT_TECHNOLOGY,
        "base_case.technology",
    )
    _validate_technology(
        config.project.technology, ETES_TECHNOLOGY, "project.technology"
    )
    _validate_dispatch_strategy(config.project.dispatch_strategy)
    _validate_asset_life_for_analysis(
        config.base_case.economics.asset_life_years,
        config.analysis.period_years,
        "base_case.economics.asset_life_years",
    )
    _validate_asset_life_for_analysis(
        config.project.economics.asset_life_years,
        config.analysis.period_years,
        "project.economics.asset_life_years",
    )
    _validate_direct_electric_heat(
        config.project.failover.technology,
        "project.failover.technology",
    )
    _validate_positive_efficiency(
        config.project.failover.thermal_efficiency,
        "project.failover.thermal_efficiency",
    )
    _validate_asset_life_for_analysis(
        config.project.failover.economics.asset_life_years,
        config.analysis.period_years,
        "project.failover.economics.asset_life_years",
    )
    _validate_tariff_reference(
        tariffs_by_id,
        config.base_case.economics.tariff_id,
        "base_case.economics.tariff_id",
    )
    _validate_tariff_reference(
        tariffs_by_id,
        config.project.economics.tariff_id,
        "project.economics.tariff_id",
    )
    _validate_tariff_reference(
        tariffs_by_id,
        config.project.failover.economics.tariff_id,
        "project.failover.economics.tariff_id",
    )
    _validate_dispatch_strategy_for_tariff(
        config.project.dispatch_strategy,
        tariffs_by_id[config.project.economics.tariff_id],
    )


def _tariffs_by_id(tariffs: Sequence[EnergyTariff]) -> dict[str, EnergyTariff]:
    if not tariffs:
        raise ScenarioError("At least one tariff must be specified.")

    tariff_by_id: dict[str, EnergyTariff] = {}
    for tariff in tariffs:
        try:
            validate_tariff(tariff)
        except TariffError as exc:
            raise ScenarioError(str(exc)) from exc
        if tariff.tariff_id in tariff_by_id:
            raise ScenarioError(f"Duplicate tariff id: {tariff.tariff_id}.")
        tariff_by_id[tariff.tariff_id] = tariff
    return tariff_by_id


def _validate_tariff_reference(
    tariffs_by_id: Mapping[str, EnergyTariff], tariff_id: str, field_name: str
) -> None:
    if tariff_id not in tariffs_by_id:
        raise ScenarioError(f"{field_name} references unknown tariff: {tariff_id}.")


def _validate_technology(value: str, expected_value: str, field_name: str) -> None:
    if value != expected_value:
        raise ScenarioError(f"{field_name} must be '{expected_value}'.")


def _validate_direct_electric_heat(technology: str, field_name: str) -> None:
    _validate_technology(technology, DIRECT_ELECTRIC_HEAT_TECHNOLOGY, field_name)


def _validate_dispatch_strategy(config: EtesDispatchStrategy) -> None:
    if config.name not in (
        GREEDY_CHARGE_THEN_DISCHARGE_STRATEGY,
        TOU_CHARGE_THEN_DISCHARGE_STRATEGY,
    ):
        raise ScenarioError(
            "project.dispatch_strategy.name must be one of: "
            f"{GREEDY_CHARGE_THEN_DISCHARGE_STRATEGY}, "
            f"{TOU_CHARGE_THEN_DISCHARGE_STRATEGY}."
        )
    if config.name == GREEDY_CHARGE_THEN_DISCHARGE_STRATEGY:
        if config.charge_rate_names:
            raise ScenarioError(
                "project.dispatch_strategy.charge_rate_names is only valid for "
                f"'{TOU_CHARGE_THEN_DISCHARGE_STRATEGY}'."
            )
        return

    if not config.charge_rate_names:
        raise ScenarioError(
            "project.dispatch_strategy.charge_rate_names must list at least one "
            "import tariff rate for TOU charging."
        )
    if len(set(config.charge_rate_names)) != len(config.charge_rate_names):
        raise ScenarioError(
            "project.dispatch_strategy.charge_rate_names cannot contain repeats."
        )


def _validate_dispatch_strategy_for_tariff(
    config: EtesDispatchStrategy, tariff: EnergyTariff
) -> None:
    if config.name != TOU_CHARGE_THEN_DISCHARGE_STRATEGY:
        return

    import_rate_names = {rate.name for rate in tariff.import_rates}
    unknown_rate_names = sorted(set(config.charge_rate_names) - import_rate_names)
    if unknown_rate_names:
        raise ScenarioError(
            "project.dispatch_strategy.charge_rate_names references unknown import "
            f"tariff rate(s): {', '.join(unknown_rate_names)}."
        )


def _validate_asset_life_for_analysis(
    asset_life_years: int, period_years: int, field_name: str
) -> None:
    if not isinstance(asset_life_years, int) or asset_life_years <= 0:
        raise ScenarioError(f"{field_name} must be a positive integer.")
    if asset_life_years < period_years:
        raise ScenarioError(
            f"{field_name} cannot be shorter than analysis.period_years until "
            "replacement modelling is implemented."
        )
