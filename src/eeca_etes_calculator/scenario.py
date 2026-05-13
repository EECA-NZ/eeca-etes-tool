"""Project-vs-base scenario runner for ETES screening."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import time
from pathlib import Path
from typing import Any, Sequence, cast

import yaml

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
    TariffRatePeriod,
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
class EtesProjectScenario:
    """Explicit ETES project scenario."""

    name: str
    technology: str
    heat_stream_ids: tuple[str, ...] | None
    dispatch_strategy: EtesDispatchStrategy
    store: EtesStoreConfig
    economics: AnnualCostAssumptions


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
class ProjectCaseResult:
    """Evaluated ETES project heat supply and economics."""

    config: EtesProjectScenario
    simulation: SimulationResult
    economics: AnnualEconomicsResult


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
    scenario_path = Path(path).expanduser()
    with scenario_path.open(encoding="utf-8") as yaml_file:
        try:
            raw_config = yaml.safe_load(yaml_file)
        except yaml.YAMLError as exc:
            raise ScenarioError(f"Could not parse scenario YAML: {exc}") from exc

    scenario_data = _require_mapping(raw_config, "scenario")
    _validate_fields(
        scenario_data,
        "scenario",
        {"name", "demand_profile", "tariffs", "analysis", "base_case", "project"},
    )
    demand_profile_path = _resolve_reference_path(
        scenario_path,
        _require_text(scenario_data, "demand_profile", "scenario"),
    )
    config = ProjectScenarioConfig(
        name=_require_text(scenario_data, "name", "scenario"),
        demand_profile_path=demand_profile_path,
        tariffs=_parse_tariff_source(
            _require_child_mapping(scenario_data, "tariffs", "scenario"),
            scenario_path,
        ),
        analysis=_parse_analysis(
            _require_child_mapping(scenario_data, "analysis", "scenario")
        ),
        base_case=_parse_base_case(
            _require_child_mapping(scenario_data, "base_case", "scenario")
        ),
        project=_parse_project(
            _require_child_mapping(scenario_data, "project", "scenario")
        ),
    )
    _validate_scenario_cases(config)
    return config


def run_project_scenario(config: ProjectScenarioConfig) -> ProjectScenarioResult:
    """Load demand data and evaluate project-minus-base annual economics."""
    _validate_analysis(config.analysis)
    _validate_scenario_cases(config)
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
        tariffs_by_id[config.project.economics.tariff_id],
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
    tariff: EnergyTariff,
) -> ProjectCaseResult:
    simulation = simulate_etes_store(
        profile,
        config.store,
        heat_stream_ids,
        charge_allowed_by_timestep=_resolve_charge_permissions(
            profile,
            tariff,
            config.dispatch_strategy,
        ),
    )
    electricity_cost_nzd = _calculate_import_cost(
        tariff,
        tuple(
            TimedEnergy(
                timestamp=timestep.timestamp,
                energy_kwh=timestep.energy.electricity_input_kwh,
            )
            for timestep in simulation.timesteps
        ),
    )
    return ProjectCaseResult(
        config=config,
        simulation=simulation,
        economics=calculate_annual_economics(
            simulation,
            config.economics,
            discount_rate,
            electricity_cost_nzd,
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
        project_unmet_heat_kwh=project.simulation.summary.energy.unmet_heat_kwh,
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
    if not math.isfinite(config.thermal_efficiency) or config.thermal_efficiency <= 0:
        raise ScenarioError("thermal_efficiency must be finite and greater than 0.")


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


def _parse_analysis(data: Mapping[str, Any]) -> ScenarioAnalysis:
    _validate_fields(
        data,
        "scenario.analysis",
        {"period_years", "discount_rate", "profile_basis"},
    )
    analysis = ScenarioAnalysis(
        period_years=_require_int(data, "period_years", "scenario.analysis"),
        discount_rate=_require_float(data, "discount_rate", "scenario.analysis"),
        profile_basis=_require_text(data, "profile_basis", "scenario.analysis"),
    )
    _validate_analysis(analysis)
    return analysis


def _parse_tariff_source(
    data: Mapping[str, Any], scenario_path: Path
) -> tuple[EnergyTariff, ...]:
    if "file" in data:
        _validate_fields(data, "scenario.tariffs", {"file"})
        tariff_path = _resolve_reference_path(
            scenario_path,
            _require_text(data, "file", "scenario.tariffs"),
        )
        tariff_data = _require_mapping(
            _load_yaml_file(tariff_path, "tariff file"), "tariff file"
        )
        _validate_fields(tariff_data, "tariff file", {"tariffs"})
        return _parse_tariff_items(
            _require_list(tariff_data, "tariffs", "tariff file"),
            "tariff file.tariffs",
        )

    _validate_fields(data, "scenario.tariffs", {"items"})
    return _parse_tariff_items(
        _require_list(data, "items", "scenario.tariffs"),
        "scenario.tariffs.items",
    )


def _load_yaml_file(path: Path, label: str) -> Any:
    with path.open(encoding="utf-8") as yaml_file:
        try:
            return yaml.safe_load(yaml_file)
        except yaml.YAMLError as exc:
            raise ScenarioError(f"Could not parse {label} YAML: {exc}") from exc


def _parse_tariff_items(data: list[Any], section_name: str) -> tuple[EnergyTariff, ...]:
    if not data:
        raise ScenarioError(f"{section_name} must contain at least one tariff.")

    tariffs = tuple(
        _parse_tariff(_require_mapping(item, f"{section_name}[{index}]"), index)
        for index, item in enumerate(data)
    )
    _tariffs_by_id(tariffs)
    return tariffs


def _parse_tariff(data: Mapping[str, Any], index: int) -> EnergyTariff:
    section_name = f"tariff[{index}]"
    _validate_fields(data, section_name, {"id", "name", "import_rates", "export_rates"})
    return EnergyTariff(
        tariff_id=_require_text(data, "id", section_name),
        name=_require_text(data, "name", section_name),
        import_rates=_parse_rate_periods(
            _require_list(data, "import_rates", section_name),
            f"{section_name}.import_rates",
        ),
        export_rates=_parse_rate_periods(
            _require_list(data, "export_rates", section_name),
            f"{section_name}.export_rates",
        ),
    )


def _parse_rate_periods(
    data: list[Any], section_name: str
) -> tuple[TariffRatePeriod, ...]:
    if not data:
        raise ScenarioError(f"{section_name} must contain at least one rate period.")
    return tuple(
        _parse_rate_period(_require_mapping(item, f"{section_name}[{index}]"), index)
        for index, item in enumerate(data)
    )


def _parse_rate_period(data: Mapping[str, Any], index: int) -> TariffRatePeriod:
    section_name = f"rate[{index}]"
    _validate_fields(
        data,
        section_name,
        {"name", "months", "start_time", "end_time", "price_nzd_per_kwh"},
    )
    return TariffRatePeriod(
        name=_require_text(data, "name", section_name),
        months=_require_months(data, "months", section_name),
        start_time=_require_time(data, "start_time", section_name),
        end_time=_require_time(data, "end_time", section_name),
        price_nzd_per_kwh=_require_float(data, "price_nzd_per_kwh", section_name),
    )


def _parse_base_case(data: Mapping[str, Any]) -> DirectElectricHeatBaseCase:
    _validate_fields(
        data,
        "scenario.base_case",
        {
            "name",
            "technology",
            "heat_stream_ids",
            "thermal_efficiency",
            "economics",
        },
    )
    technology = _require_text(data, "technology", "scenario.base_case")
    _validate_technology(
        technology,
        DIRECT_ELECTRIC_HEAT_TECHNOLOGY,
        "scenario.base_case.technology",
    )
    return DirectElectricHeatBaseCase(
        name=_require_text(data, "name", "scenario.base_case"),
        technology=technology,
        heat_stream_ids=_require_heat_stream_ids(data, "scenario.base_case"),
        thermal_efficiency=_require_float(
            data, "thermal_efficiency", "scenario.base_case"
        ),
        economics=_parse_economics(
            _require_child_mapping(data, "economics", "scenario.base_case"),
            "scenario.base_case.economics",
        ),
    )


def _parse_project(data: Mapping[str, Any]) -> EtesProjectScenario:
    _validate_fields(
        data,
        "scenario.project",
        {
            "name",
            "technology",
            "heat_stream_ids",
            "dispatch_strategy",
            "store",
            "economics",
        },
    )
    technology = _require_text(data, "technology", "scenario.project")
    _validate_technology(technology, ETES_TECHNOLOGY, "scenario.project.technology")
    return EtesProjectScenario(
        name=_require_text(data, "name", "scenario.project"),
        technology=technology,
        heat_stream_ids=_require_heat_stream_ids(data, "scenario.project"),
        dispatch_strategy=_parse_dispatch_strategy(
            _require_child_mapping(data, "dispatch_strategy", "scenario.project")
        ),
        store=_parse_store(
            _require_child_mapping(data, "store", "scenario.project"),
        ),
        economics=_parse_economics(
            _require_child_mapping(data, "economics", "scenario.project"),
            "scenario.project.economics",
        ),
    )


def _parse_dispatch_strategy(data: Mapping[str, Any]) -> EtesDispatchStrategy:
    _validate_fields(
        data,
        "scenario.project.dispatch_strategy",
        {"name"},
        {"charge_rate_names"},
    )
    dispatch_strategy = EtesDispatchStrategy(
        name=_require_text(data, "name", "scenario.project.dispatch_strategy"),
        charge_rate_names=_optional_text_tuple(
            data, "charge_rate_names", "scenario.project.dispatch_strategy"
        ),
    )
    _validate_dispatch_strategy(dispatch_strategy)
    return dispatch_strategy


def _parse_store(data: Mapping[str, Any]) -> EtesStoreConfig:
    _validate_fields(
        data,
        "scenario.project.store",
        {
            "storage_capacity_kwh",
            "charge_power_kw_e",
            "discharge_power_kw_th",
            "round_trip_efficiency",
            "standing_loss_fraction_per_hour",
            "initial_soc_kwh",
        },
    )
    return EtesStoreConfig(
        storage_capacity_kwh=_require_float(
            data, "storage_capacity_kwh", "scenario.project.store"
        ),
        charge_power_kw_e=_require_float(
            data, "charge_power_kw_e", "scenario.project.store"
        ),
        discharge_power_kw_th=_require_float(
            data, "discharge_power_kw_th", "scenario.project.store"
        ),
        round_trip_efficiency=_require_float(
            data, "round_trip_efficiency", "scenario.project.store"
        ),
        standing_loss_fraction_per_hour=_require_float(
            data, "standing_loss_fraction_per_hour", "scenario.project.store"
        ),
        initial_soc_kwh=_require_float(
            data, "initial_soc_kwh", "scenario.project.store"
        ),
    )


def _parse_economics(
    data: Mapping[str, Any], section_name: str
) -> AnnualCostAssumptions:
    _validate_fields(
        data,
        section_name,
        {
            "capex_nzd",
            "asset_life_years",
            "tariff_id",
            "fixed_om_nzd_per_year",
            "variable_om_nzd_per_kwh_th",
        },
    )
    return AnnualCostAssumptions(
        capex_nzd=_require_float(data, "capex_nzd", section_name),
        asset_life_years=_require_int(data, "asset_life_years", section_name),
        tariff_id=_require_text(data, "tariff_id", section_name),
        fixed_om_nzd_per_year=_require_float(
            data, "fixed_om_nzd_per_year", section_name
        ),
        variable_om_nzd_per_kwh_th=_require_float(
            data, "variable_om_nzd_per_kwh_th", section_name
        ),
    )


def _resolve_reference_path(scenario_path: Path, path_text: str) -> Path:
    reference_path = Path(path_text).expanduser()
    if reference_path.is_absolute():
        return reference_path
    return scenario_path.parent / reference_path


def _require_mapping(value: Any, section_name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ScenarioError(f"{section_name} must be a mapping.")
    if not all(isinstance(key, str) for key in value):
        raise ScenarioError(f"{section_name} field names must be strings.")
    return cast(Mapping[str, Any], value)


def _require_child_mapping(
    data: Mapping[str, Any], key: str, section_name: str
) -> Mapping[str, Any]:
    return _require_mapping(data[key], f"{section_name}.{key}")


def _validate_fields(
    data: Mapping[str, Any],
    section_name: str,
    expected_fields: set[str],
    optional_fields: set[str] | None = None,
) -> None:
    optional_fields = optional_fields or set()
    actual_fields = set(data)
    missing_fields = sorted(expected_fields - actual_fields)
    if missing_fields:
        raise ScenarioError(
            f"{section_name} is missing required field(s): "
            f"{', '.join(missing_fields)}."
        )

    unknown_fields = sorted(actual_fields - expected_fields - optional_fields)
    if unknown_fields:
        raise ScenarioError(
            f"{section_name} contains unknown field(s): "
            f"{', '.join(unknown_fields)}."
        )


def _require_text(data: Mapping[str, Any], key: str, section_name: str) -> str:
    value = data[key]
    if not isinstance(value, str) or not value:
        raise ScenarioError(f"{section_name}.{key} must be a non-empty string.")
    return value


def _require_heat_stream_ids(
    data: Mapping[str, Any], section_name: str
) -> tuple[str, ...]:
    value = data["heat_stream_ids"]
    if not isinstance(value, list) or not value:
        raise ScenarioError(
            f"{section_name}.heat_stream_ids must be a non-empty list of strings."
        )
    if not all(isinstance(item, str) and item for item in value):
        raise ScenarioError(
            f"{section_name}.heat_stream_ids must be a non-empty list of strings."
        )

    heat_stream_ids = tuple(value)
    if len(set(heat_stream_ids)) != len(heat_stream_ids):
        raise ScenarioError(f"{section_name}.heat_stream_ids cannot contain repeats.")
    return heat_stream_ids


def _optional_text_tuple(
    data: Mapping[str, Any], key: str, section_name: str
) -> tuple[str, ...]:
    if key not in data:
        return ()
    return _require_text_tuple(data, key, section_name)


def _require_text_tuple(
    data: Mapping[str, Any], key: str, section_name: str
) -> tuple[str, ...]:
    value = _require_list(data, key, section_name)
    if not value:
        raise ScenarioError(f"{section_name}.{key} must not be empty.")
    if not all(isinstance(item, str) and item for item in value):
        raise ScenarioError(f"{section_name}.{key} must contain strings.")
    return tuple(value)


def _require_months(
    data: Mapping[str, Any], key: str, section_name: str
) -> tuple[int, ...]:
    value = _require_list(data, key, section_name)
    if not value:
        raise ScenarioError(f"{section_name}.{key} must not be empty.")
    if any(isinstance(item, bool) or not isinstance(item, int) for item in value):
        raise ScenarioError(f"{section_name}.{key} must contain month numbers.")
    return tuple(value)


def _require_time(data: Mapping[str, Any], key: str, section_name: str) -> time:
    value = _require_text(data, key, section_name)
    try:
        return time.fromisoformat(value)
    except ValueError as exc:
        raise ScenarioError(f"{section_name}.{key} must use HH:MM format.") from exc


def _require_list(data: Mapping[str, Any], key: str, section_name: str) -> list[Any]:
    value = data[key]
    if not isinstance(value, list):
        raise ScenarioError(f"{section_name}.{key} must be a list.")
    return value


def _require_float(data: Mapping[str, Any], key: str, section_name: str) -> float:
    value = data[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ScenarioError(f"{section_name}.{key} must be a number.")
    return float(value)


def _require_int(data: Mapping[str, Any], key: str, section_name: str) -> int:
    value = data[key]
    if isinstance(value, bool) or not isinstance(value, int):
        raise ScenarioError(f"{section_name}.{key} must be an integer.")
    return value
