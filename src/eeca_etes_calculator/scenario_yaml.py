"""YAML parsing for explicit project-vs-base scenario configurations."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import time
from pathlib import Path
from typing import Any, cast

import yaml

from eeca_etes_calculator.economics import AnnualCostAssumptions
from eeca_etes_calculator.scenario import (
    DIRECT_ELECTRIC_HEAT_TECHNOLOGY,
    ETES_TECHNOLOGY,
    DirectElectricFailover,
    DirectElectricHeatBaseCase,
    EtesDispatchStrategy,
    EtesProjectScenario,
    ProjectScenarioConfig,
    ScenarioAnalysis,
    ScenarioError,
    validate_project_scenario_config,
)
from eeca_etes_calculator.simulation import EtesStoreConfig
from eeca_etes_calculator.tariff import EnergyTariff, TariffRatePeriod


def load_project_scenario_config(path: str | Path) -> ProjectScenarioConfig:
    """Load an explicit project-vs-base scenario configuration from YAML."""
    scenario_path = Path(path).expanduser()
    raw_config = _load_yaml_file(scenario_path, "scenario")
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
    validate_project_scenario_config(config)
    return config


def _parse_analysis(data: Mapping[str, Any]) -> ScenarioAnalysis:
    _validate_fields(
        data,
        "scenario.analysis",
        {"period_years", "discount_rate", "profile_basis"},
    )
    return ScenarioAnalysis(
        period_years=_require_int(data, "period_years", "scenario.analysis"),
        discount_rate=_require_float(data, "discount_rate", "scenario.analysis"),
        profile_basis=_require_text(data, "profile_basis", "scenario.analysis"),
    )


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

    return tuple(
        _parse_tariff(_require_mapping(item, f"{section_name}[{index}]"), index)
        for index, item in enumerate(data)
    )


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
    _require_technology(
        data,
        "technology",
        "scenario.base_case",
        DIRECT_ELECTRIC_HEAT_TECHNOLOGY,
    )
    return DirectElectricHeatBaseCase(
        name=_require_text(data, "name", "scenario.base_case"),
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
            "failover",
        },
    )
    _require_technology(data, "technology", "scenario.project", ETES_TECHNOLOGY)
    return EtesProjectScenario(
        name=_require_text(data, "name", "scenario.project"),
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
        failover=_parse_failover(
            _require_child_mapping(data, "failover", "scenario.project")
        ),
    )


def _parse_failover(data: Mapping[str, Any]) -> DirectElectricFailover:
    _validate_fields(
        data,
        "scenario.project.failover",
        {"technology", "thermal_efficiency", "economics"},
    )
    _require_technology(
        data,
        "technology",
        "scenario.project.failover",
        DIRECT_ELECTRIC_HEAT_TECHNOLOGY,
    )
    return DirectElectricFailover(
        thermal_efficiency=_require_float(
            data, "thermal_efficiency", "scenario.project.failover"
        ),
        economics=_parse_economics(
            _require_child_mapping(data, "economics", "scenario.project.failover"),
            "scenario.project.failover.economics",
        ),
    )


def _parse_dispatch_strategy(data: Mapping[str, Any]) -> EtesDispatchStrategy:
    _validate_fields(
        data,
        "scenario.project.dispatch_strategy",
        {"name"},
        {"charge_rate_names"},
    )
    return EtesDispatchStrategy(
        name=_require_text(data, "name", "scenario.project.dispatch_strategy"),
        charge_rate_names=_optional_text_tuple(
            data, "charge_rate_names", "scenario.project.dispatch_strategy"
        ),
    )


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


def _require_technology(
    data: Mapping[str, Any], key: str, section_name: str, expected_value: str
) -> None:
    value = _require_text(data, key, section_name)
    if value != expected_value:
        raise ScenarioError(f"{section_name}.{key} must be '{expected_value}'.")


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
