"""Worker-only package discovery and installed signature metadata."""

from enum import Enum
from importlib import import_module, metadata, util
from inspect import Parameter, signature
from pathlib import Path

import pyomo.environ as pyo
from pyomo.environ import units as u
from idaes.core.base.costing_base import (
    FlowsheetCostingBlockData,
    register_idaes_currency_units,
)
from ..workspace import load_custom_module
from .schema import identifier

SSLW_METHODS = (
    "cost_fired_heater",
    "cost_compressor",
    "cost_heat_exchanger",
    "cost_pump",
    "cost_turbine",
    "cost_fan",
    "cost_blower",
    "cost_horizontal_vessel",
    "cost_vertical_vessel",
    "cost_vessel",
)


def allowed_keys(name):
    vessel = {
        "material_type",
        "shell_thickness",
        "include_platforms_ladders",
        "vessel_diameter",
        "vessel_length",
        "number_of_units",
    }
    vertical = vessel | {
        "weight_limit",
        "aspect_ratio_range",
        "number_of_trays",
        "tray_material",
        "tray_type",
    }
    return {
        "cost_fired_heater": {"integer", "heat_source", "material_type"},
        "cost_compressor": {
            "integer",
            "compressor_type",
            "drive_type",
            "material_type",
        },
        "cost_heat_exchanger": {"integer", "hx_type", "material_type", "tube_length"},
        "cost_pump": {
            "integer",
            "pump_type",
            "material_type",
            "pump_type_factor",
            "motor_type",
        },
        "cost_turbine": {"integer"},
        "cost_fan": {"integer", "fan_type", "fan_head_factor", "material_type"},
        "cost_blower": {"integer", "blower_type", "material_type"},
        "cost_horizontal_vessel": vessel,
        "cost_vertical_vessel": vertical,
        "cost_vessel": vertical | {"vertical"},
        "get_REE_costing": {
            "cost_accounts",
            "source",
            "scaled_param",
            "n_equip",
            "scale_down_parallel_equip",
        },
    }.get(name)


def indices():
    register_idaes_currency_units()
    return [
        dict(
            year=y,
            cepci=round(
                u.convert_value(
                    500, from_units=u.USD_CE500, to_units=getattr(u, f"USD_{y}")
                ),
                8,
            ),
        )
        for y in range(1990, 2024)
    ]


def arguments(fn):
    if fn is None:
        return []
    args = []
    params = list(signature(fn).parameters.values())
    if not params or params[0].kind not in (
        Parameter.POSITIONAL_ONLY,
        Parameter.POSITIONAL_OR_KEYWORD,
    ):
        raise ValueError("Expected a costing block argument")
    for param in params[1:]:
        name, default = param.name, param.default
        if fn.__name__ == "get_REE_costing" and name not in allowed_keys(fn.__name__):
            continue
        if name == "CE_index_year":
            continue
        if param.kind not in (Parameter.KEYWORD_ONLY, Parameter.POSITIONAL_OR_KEYWORD):
            raise ValueError(f"Unsupported signature for {name}")
        required = default is Parameter.empty
        choices = []
        if required:
            default = None
        if isinstance(default, Enum):
            kind, choices, default = (
                "enum",
                list(type(default).__members__),
                default.name,
            )
        elif name == "shell_thickness":
            kind, default = (
                "quantity",
                dict(value=pyo.value(u.convert(default, to_units=u.inch)), unit="inch"),
            )
        elif name in ("vessel_length", "vessel_diameter", "scaled_param"):
            kind = "target"
        elif name == "cost_accounts":
            kind = "strings"
        elif isinstance(default, bool) or param.annotation is bool:
            kind = "boolean"
        elif (
            isinstance(default, int)
            or name in ("source", "number_of_trays")
            or param.annotation is int
        ):
            kind = "integer"
        elif isinstance(default, float) or param.annotation is float:
            kind = "number"
        else:
            raise ValueError(f"Unsupported argument {name}")
        args.append(
            dict(
                name=name,
                label=name.replace("_", " ").capitalize(),
                kind=kind,
                required=required,
                choices=choices,
                default=default,
            )
        )
    keys = allowed_keys(fn.__name__)
    if keys is not None and {a["name"] for a in args} != keys:
        raise ValueError(f"Incompatible signature for {fn.__name__}")
    return args


def compatible(unit, method):
    if method == "cost_fired_heater":
        return hasattr(unit, "heat_duty") and hasattr(unit, "control_volume")
    if method == "cost_heat_exchanger":
        return hasattr(unit, "area") and (
            hasattr(unit, "hot_side") or hasattr(unit, "tube")
        )
    if method.endswith("vessel"):
        return True  # May use explicit geometry references.
    if not hasattr(unit, "work_mechanical") or not hasattr(unit.config, "compressor"):
        return False
    if method == "cost_turbine":
        return not unit.config.compressor
    if not unit.config.compressor:
        return False
    assumption = unit.config.thermodynamic_assumption.name
    if method == "cost_pump":
        return assumption == "pump"
    return (
        assumption == "isentropic"
        if method == "cost_compressor"
        else assumption != "pump"
    )


def probe(package, project, units):
    """Return wire metadata and private construction handles, or a classified failure."""
    info = dict(
        id=package,
        available=False,
        version=None,
        reason=None,
        base_year=None,
        methods=[],
    )
    root, module_name, cls_name, distribution = {
        "idaes_sslw": (
            "idaes",
            "idaes.models.costing.SSLW",
            "SSLWCosting",
            "idaes-pse",
        ),
        "watertap": ("watertap", "watertap.costing", "WaterTAPCosting", "watertap"),
        "prommis": (
            "prommis",
            "prommis.uky.costing.ree_plant_capcost",
            "QGESSCosting",
            "prommis",
        ),
        "custom": ("custom", "custom.costing", "Costing", None),
    }[package]
    stage = "Import failed"
    try:
        if package == "custom":
            folder = Path(project) / "custom"
            if not (
                (folder / "costing.py").is_file()
                or (folder / "costing/__init__.py").is_file()
            ):
                return {**info, "reason": "Missing custom.costing"}, None
            module = load_custom_module(module_name, project)
            info["version"] = getattr(module, "__version__", None)
        else:
            if util.find_spec(root) is None:
                return {**info, "reason": f"Missing package {root}"}, None
            module = import_module(module_name)
            try:
                info["version"] = metadata.version(distribution)
            except metadata.PackageNotFoundError:
                info["version"] = getattr(module, "__version__", None)
        stage = "Incompatible version"
        factory = getattr(module, cls_name)
        data = factory._ComponentDataClass
        if (
            not issubclass(data, FlowsheetCostingBlockData)
            or data is FlowsheetCostingBlockData
        ):
            raise TypeError("Requires concrete flowsheet costing data")
        if package == "idaes_sslw":
            methods = {name: getattr(data, name) for name in SSLW_METHODS}
        elif package == "prommis":
            methods = {"get_REE_costing": data.get_REE_costing}
            signature(data.get_REE_costing).bind(
                None,
                source=1,
                cost_accounts=[],
                scaled_param=None,
                CE_index_year="2018",
            )
            signature(data.build_process_costs).bind(
                None,
                CE_index_year="2018",
                fixed_OM=False,
                variable_OM=False,
                calculate_NPV=False,
            )
        elif package == "watertap":
            methods = {"default": None}
        else:
            methods = module.METHODS
            if (
                not isinstance(methods, dict)
                or not methods
                or not all(map(callable, methods.values()))
            ):
                raise TypeError("Expected METHODS mapping of public costing callables")
        if package != "prommis":
            signature(data.cost_process).bind(None)
            signature(data.initialize).bind(None)
        model = pyo.ConcreteModel()
        model.costing = factory()
        currency = str(getattr(model.costing, "base_currency", ""))
        if currency[-4:].isdigit():
            info["base_year"] = int(currency[-4:])
        records = []
        for name, fn in methods.items():
            identifier(name)
            ids = []
            for key, unit in units.items():
                if package == "idaes_sslw" and not compatible(unit, name):
                    continue
                if package == "watertap":
                    try:
                        model.costing._get_costing_method_for(unit)
                    except (KeyError, AttributeError, ValueError, RuntimeError):
                        continue
                ids.append(key)
            records.append(
                dict(
                    id=name,
                    label=name.removeprefix("cost_").replace("_", " ").title(),
                    unit_ids=ids,
                    kwargs=arguments(fn),
                )
            )
        return {**info, "available": True, "methods": records}, (factory, methods)
    except Exception as exc:
        return {**info, "reason": f"{stage}: {exc}"}, None
