"""Native block lifecycle shared by the private worker and exported scripts."""

import math
from inspect import signature
import pyomo.environ as pyo
from pyomo.environ import units as u
from pyomo.contrib.pynumero.asl import AmplInterface
from idaes.core import UnitModelCostingBlock, UnitModelBlockData
from idaes.core.base.costing_base import FlowsheetCostingBlockData
from idaes.core.scaling import AutoScaler
from idaes.core.util.model_statistics import degrees_of_freedom
from ..kernel.specs import find_target
from ..workspace import parse_units
from .packages import arguments, compatible
from .finance import hours


def scalar(m, path):
    obj = find_target(m, path)
    if obj.ctype not in (pyo.Var, pyo.Param, pyo.Expression):
        raise ValueError(f"Expected a numeric scalar at {path}")
    return obj


def converted(expr, units):
    result = pyo.value(u.convert(expr, to_units=units))
    if not math.isfinite(result):
        raise ValueError(f"Nonfinite value for {expr}")
    return result


def rates(m, spec, *, validate_only=False):
    charged = set()

    def hourly(term, unit):
        obj = scalar(m, term["target"])
        if "sign" in term:
            if id(obj) in charged:
                raise ValueError("Duplicate charge for the same component")
            charged.add(id(obj))
        expr = u.convert(obj, to_units=parse_units(unit) / u.h)
        if validate_only:
            return 0
        value = term.get("sign", 1) * pyo.value(expr)
        if not math.isfinite(value) or value < 0:
            raise ValueError(f"Invalid signed rate for {term['target']}: {value}")
        return value

    product = spec["product"]
    q = hourly(product, product["unit"])
    if not validate_only and q <= 0:
        raise ValueError(f"Nonpositive production at {product['target']}: {q}")
    return dict(
        product=q,
        rates={
            key: sum(hourly(t, item["unit"]) for t in item["terms"])
            for key, item in spec["utilities"].items()
        },
    )


def resolve_arguments(m, fn, kwargs, package):
    fields = {a["name"]: a for a in arguments(fn)}
    extra = kwargs.keys() - fields.keys()
    missing = {k for k, v in fields.items() if v["required"]} - kwargs.keys()
    if extra or missing:
        raise ValueError(
            f"Unknown arguments {sorted(extra)}, missing {sorted(missing)}"
        )
    result = {}
    for key, v in kwargs.items():
        arg = fields[key]
        kind = arg["kind"]
        if kind == "enum" and v in arg["choices"]:
            v = type(signature(fn).parameters[key].default)[v]
        elif kind == "target" and isinstance(v, dict) and "target" in v:
            v = scalar(m, v["target"])
            if key in ("vessel_length", "vessel_diameter"):
                u.convert(v, to_units=u.inch)
        elif (
            kind == "quantity"
            and isinstance(v, dict)
            and "unit" in v
            and v["value"] > 0
        ):
            v = u.convert(v["value"] * parse_units(v["unit"]), to_units=u.inch)
        elif kind == "boolean" and type(v) is bool:
            pass
        elif kind == "integer" and type(v) is int and v > 0:
            pass
        elif kind == "number" and type(v) in (float, int) and v > 0:
            pass
        elif kind == "strings" and isinstance(v, list) and v and len(set(v)) == len(v):
            pass
        else:
            raise ValueError(f"Invalid {kind} argument {key}")
        result[key] = v
    return result


def check_basis(spec):
    b = spec["basis"]
    for key in ("base", "target"):
        year = b[key + "_year"]
        index = b["cepci_" + key]
        if key == "base" or index["provenance"] == "library_default":
            actual = u.convert_value(
                500, from_units=u.USD_CE500, to_units=getattr(u, f"USD_{year}")
            )
            if not math.isclose(index["value"], actual, rel_tol=1e-12):
                raise ValueError(
                    f"Index does not match registered USD_{year} ({actual:g})"
                )


def prepare(m, spec, methods, *, solved=True):
    check_basis(spec)
    if m.fs.config.dynamic:
        raise ValueError("Dynamic costing requires an explicit time basis")
    if hasattr(m.fs, "costing") or any(
        isinstance(b, FlowsheetCostingBlockData)
        for b in m.component_data_objects(pyo.Block)
    ):
        raise ValueError("Flowsheet already has costing")
    plan = []
    for key, item in spec["units"].items():
        unit = m.fs.component(key)
        if not isinstance(unit, UnitModelBlockData) or hasattr(unit, "costing"):
            raise ValueError(f"Missing unit or costing collision at {key}")
        method = item["method"]
        if method not in methods:
            raise ValueError(f"Unknown costing method {method}")
        fn = methods[method]
        args = resolve_arguments(m, fn, item["kwargs"], spec["package"])
        if spec["package"] == "prommis":
            if solved and not pyo.value(args["scaled_param"]) > 0:
                raise ValueError("PrOMMiS requires a positive scaling parameter")
            args["CE_index_year"] = str(spec["basis"]["base_year"])
        if spec["package"] == "idaes_sslw":
            if not compatible(unit, method):
                raise ValueError(f"Incompatible method {method} on {key}")
            t = m.fs.time.first()
            positive = []
            if method.endswith("vessel"):
                for dim in ("diameter", "length"):
                    geometry = args.get("vessel_" + dim, getattr(unit, dim, None))
                    if geometry is None:
                        raise ValueError(f"Missing vessel {dim} on {key}")
                    positive.append(u.convert(geometry, to_units=u.inch))
            elif method == "cost_heat_exchanger":
                positive.append(unit.area)
                if hasattr(unit, "hot_side"):
                    positive.append(unit.hot_side.properties_in[t].pressure)
            else:
                state = unit.control_volume.properties_in[t]
                positive.append(state.pressure)
                if method == "cost_fired_heater":
                    positive.append(unit.heat_duty[t])
                else:
                    positive.append(
                        (-1 if method == "cost_turbine" else 1)
                        * unit.work_mechanical[t]
                    )
                    if method == "cost_pump":
                        positive.extend(
                            [unit.deltaP[t], state.dens_mass, state.flow_vol]
                        )
                    if method == "cost_fan":
                        positive.append(state.flow_vol)
            if solved:
                for expr in positive:
                    value = pyo.value(expr)
                    if not math.isfinite(value) or value <= 0:
                        raise ValueError(
                            f"Nonpositive correlation input {expr}: {value}"
                        )
        plan.append((unit, fn, args))
    return plan


def attach(m, spec, Costing, methods):
    before = degrees_of_freedom(m)
    plan = prepare(m, spec, methods)
    package = spec["package"]
    m.fs.costing = Costing()
    cost = m.fs.costing
    if not isinstance(cost, FlowsheetCostingBlockData):
        raise ValueError("Invalid flowsheet costing block")
    if package == "watertap":
        for unit, _, _ in plan:
            try:
                cost._get_costing_method_for(unit)
            except RuntimeError as exc:
                raise ValueError(f"No WaterTAP method for {unit.local_name}") from exc
        cost.utilization_factor.fix(hours(spec) / converted(1 * cost.base_period, u.h))
    for unit, fn, args in plan:
        unit.costing = UnitModelCostingBlock(
            flowsheet_costing_block=m.fs.costing,
            costing_method=fn,
            costing_method_arguments=args,
        )
    for block in cost._registered_unit_costing:
        if any(
            not v.fixed and v.is_integer()
            for v in block.component_data_objects(pyo.Var)
        ):
            raise ValueError("Costing may not introduce integer decisions")
    registered = {
        block.unit_model.local_name for block in cost._registered_unit_costing
    }
    if registered != set(spec["units"]) or len(cost._registered_unit_costing) != len(
        plan
    ):
        raise ValueError("Costing registration mismatch")
    if package == "prommis":
        cost.build_process_costs(
            CE_index_year=str(spec["basis"]["base_year"]),
            fixed_OM=False,
            variable_OM=False,
            calculate_NPV=False,
        )
        if hasattr(cost, "costing_initialization"):
            cost.costing_initialization()
    else:
        m.fs.costing.cost_process()
        m.fs.costing.initialize()
    after = degrees_of_freedom(m)
    if before != after:
        raise ValueError(f"Costing changed degrees of freedom from {before} to {after}")
    auto = AutoScaler(overwrite=False)
    for block in [cost, *cost._registered_unit_costing]:
        auto.scale_variables_by_magnitude(block)
    if (
        AmplInterface.available()
        and all(
            c.equality for c in m.component_data_objects(pyo.Constraint, active=True)
        )
        and all(
            v.value is not None for v in m.component_data_objects(pyo.Var, active=True)
        )
    ):
        auto.scale_constraints_by_jacobian_norm(m)
    return before, after


def flow_components(expr):
    from pyomo.core.base.expression import ExpressionData, ScalarExpression
    from pyomo.core.expr.visitor import (
        identify_components,
        identify_mutable_parameters,
        identify_variables,
    )

    return {
        id(expr),
        *map(id, identify_variables(expr)),
        *map(id, identify_mutable_parameters(expr)),
        *map(id, identify_components(expr, {ExpressionData, ScalarExpression})),
    }


def collect(m, spec, original, unit_ids):
    data = rates(m, spec)
    pairs = [("product", original["product"], data["product"])]
    pairs.extend((k, v, data["rates"][k]) for k, v in original["rates"].items())
    for key, rate, current in pairs:
        if not math.isclose(current, rate, rel_tol=1e-6, abs_tol=1e-8):
            raise ArithmeticError(
                f"Physical output changed at {key}: {rate} to {current}"
            )
    package = spec["package"]
    cost = m.fs.costing
    usd = getattr(u, "USD_" + str(spec["basis"]["base_year"]))
    rows, expenses = [], []
    warnings = [
        "Steady-state screening estimate. Correlation ranges and commercial applicability are unverified."
    ]
    omitted = sorted(set(unit_ids) - spec["units"].keys())
    if omitted:
        warnings.append("Unmapped units: " + ", ".join(omitted))
    gaps = sorted(
        {"electricity", "steam", "cooling_water", "fuel", "feedstock"}
        - {v["kind"] for v in spec["utilities"].values()}
    )
    if gaps:
        warnings.append("Undeclared categories: " + ", ".join(gaps))
    for key, item in spec["units"].items():
        block = m.fs.component(key).costing
        if package == "prommis":
            value = sum(converted(v, usd) for v in block.bare_erected_cost.values())
            basis = "bare_erected"
        else:
            value = converted(block.capital_cost, usd)
            basis = "installed" if package == "watertap" else "purchased"
        if value < 0:
            raise ValueError(f"Negative capital cost for {key}")
        rows.append(
            dict(
                unit_id=key, label=key, method=item["method"], value=value, basis=basis
            )
        )
    total = sum(row["value"] for row in rows)
    aggregate = cost.total_BEC if package == "prommis" else cost.aggregate_capital_cost
    expected = converted(aggregate, usd)
    if not math.isclose(total, expected, rel_tol=1e-6, abs_tol=1e-8):
        raise ArithmeticError(f"Unit costs {total} do not reconcile to {expected}")
    if package in ("watertap", "prommis"):
        plant = (
            cost.total_plant_cost if package == "prommis" else cost.total_capital_cost
        )
        if package == "prommis":
            additions = converted(
                cost.total_installation_cost + cost.other_plant_costs, usd
            )
            if not math.isclose(
                converted(plant, usd), total + additions, rel_tol=1e-6, abs_tol=1e-8
            ):
                raise ArithmeticError(
                    "Bare erected cost and additions do not reconcile to plant cost"
                )
        rows.append(
            dict(
                unit_id=None,
                label="Plant additions",
                method=package,
                basis="plant_addition",
                value=converted(plant, usd) - total,
            )
        )
    if package == "watertap":
        paid = {
            component
            for item in spec["utilities"].values()
            for term in item["terms"]
            for component in flow_components(scalar(m, term["target"]))
        }
        for kind, terms in cost._registered_flows.items():
            if any(paid & flow_components(expr) for expr in terms):
                raise ValueError(f"Already priced by package: {kind}")
        fixed = converted(cost.total_fixed_operating_cost, usd / u.year)
        variable = converted(cost.total_variable_operating_cost, usd / u.year)
        for kind, expr in cost.aggregate_flow_costs.items():
            amount = converted(expr * cost.utilization_factor, usd / u.year)
            expenses.append(
                dict(
                    id="flow_" + kind, label=kind, kind="package_variable", value=amount
                )
            )
            variable -= amount
        for kind, value in [("package_fixed", fixed), ("package_variable", variable)]:
            expenses.append(
                dict(
                    id=kind,
                    label=kind.replace("_", " ").title(),
                    kind=kind,
                    value=value,
                )
            )
        warnings.append(
            f"Native WaterTAP rates in {cost.base_currency}/{cost.base_period} converted to {usd}/year."
        )
    elif package == "custom":
        if (
            any(cost._registered_flows.values())
            or len(cost.used_flows)
            or any(
                abs(converted(v, usd / u.year)) > 1e-8
                for v in cost.aggregate_flow_costs.values()
            )
        ):
            raise ValueError(
                "Custom binding requires purchased capital only, no operating flows"
            )
        for name in (
            "aggregate_fixed_operating_cost",
            "aggregate_variable_operating_cost",
        ):
            if abs(converted(getattr(cost, name), usd / u.year)) > 1e-8:
                raise ValueError("Custom binding requires purchased capital only")
    return dict(**data, equipment=rows, expenses=expenses, warnings=warnings)
