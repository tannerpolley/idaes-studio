"""Single-request interpreter. Solver logs never share the result channel."""

import json
import math
import re
from pathlib import Path
import sys
from typing import get_args

import pyomo.environ as pyo
from pyomo.network import Port
from pyomo.core.base.units_container import UnitsError
from idaes.core import UnitModelBlockData
from ..adapters.pipeline import run_solve_pipeline
from ..kernel.builder import build_model
from ..kernel.solver_runtime import SolverRuntime
from ..kernel.specs import find_target
from ..recovery.verify import verify
from ..workspace import FlowsheetDocument, parse_units
from .builder import attach, collect, prepare, rates
from .contracts import Diagnostic, OPERATIONS
from .finance import ledger
from .packages import indices, probe
from .schema import PackageId, Unit
from .studies import study


def fixed_specs(m, doc):
    result = {}
    for item in doc.specs:
        if item.op == "set_spec" and item.fixed:
            v = find_target(m, item.target)
            if v.fixed:
                result[v.name] = item
    return {item.target: item for item in result.values()}


def targets(m, fixed):
    """Keep the port and reference names people use in their specifications."""
    units = pyo.units
    dimensions = {
        units._get_pint_units(parse_units(name) / units.h).dimensionality
        for name in get_args(Unit)
    }
    results = {}

    def add(path, obj, spec=None):
        if path in results:
            return
        try:
            source = units.get_units(obj)
            if (
                not spec
                and units._get_pint_units(source).dimensionality not in dimensions
            ):
                return
            value = pyo.value(obj, exception=False)
            label = re.sub(r"\[([^]]+)\]", r" (\1)", path.replace("_", " "))
            label = re.sub(r"\.(?=[A-Za-z])", " · ", label).replace(",", ", ")
            results[path] = dict(
                target=path,
                label=label,
                unit_id=path.split(".")[0] if "." in path else None,
                units=spec.units if spec and spec.units else str(source),
                fixed=obj.is_fixed(),
                value=spec.value
                if spec
                else (value if value is not None and math.isfinite(value) else None),
                can_sweep=spec is not None,
            )
        except (ValueError, TypeError, ArithmeticError, AttributeError, UnitsError):
            return

    for path, item in fixed.items():
        add(path, find_target(m, path), item)

    def indexed(prefix, component):
        for idx, obj in component.items():
            items = idx if isinstance(idx, tuple) else (idx,)
            suffix = (
                ""
                if idx is None
                else "["
                + ",".join(
                    str(int(i)) if isinstance(i, float) and i.is_integer() else str(i)
                    for i in items
                )
                + "]"
            )
            add(prefix + suffix, obj)

    for port in m.fs.component_data_objects(Port, active=True):
        for key, component in port.vars.items():
            indexed(port.name.removeprefix("fs.") + "." + key, component)
    for component in m.fs.component_objects(
        (pyo.Var, pyo.Expression, pyo.Param), active=True
    ):
        indexed(component.name.removeprefix("fs."), component)
    return list(results.values())


def solve(m, doc, spec, handles, runtime, units):
    diagnostics = []
    original = {}
    options = doc.solver.get(
        "options", {k: v for k, v in doc.solver.items() if k != "name"}
    )
    for stage in ("process", "costing"):
        if stage == "costing":
            original = rates(m, spec)
            attach(m, spec, *handles)
        run = run_solve_pipeline(
            m,
            runtime,
            mode=doc.mode,
            options=options,
            hooks=m._studio_hooks,
            pipeline="auto" if stage == "process" else "direct",
            initialize=doc.initialization if stage == "process" else False,
        )
        report = verify(m, options.get("tol", 1e-8))
        violations = []
        for v in m.component_data_objects(pyo.Var, active=True):
            if (
                v.value is None
                or not math.isfinite(v.value)
                or (v.lb is not None and v.value < v.lb - 1e-8)
                or (v.ub is not None and v.value > v.ub + 1e-8)
            ):
                violations.append(f"{v.name} = {v.value}, bounds {v.bounds}")
        ok = run.status == "converged" and report.passed and not violations
        message = (
            run.error.message if run.error else run.termination_condition or run.status
        )
        if violations:
            message += f". First bound or domain violation: {violations[0]}"
        diagnostics.append(
            Diagnostic(
                stage=stage,
                code=run.status
                if run.status != "converged" or ok
                else "VERIFICATION_FAILED",
                message=f"{message}. Maximum nominal-relative residual {report.max_relative_residual}",
                worst_equation=report.worst_equation,
                max_scaled_residual=report.max_scaled_residual,
                bound_violations=len(violations),
            ).model_dump()
        )
        if not ok:
            return None, diagnostics, original
    try:
        return collect(m, spec, original, units), diagnostics, original
    except ArithmeticError as exc:
        diagnostics.append(
            Diagnostic(
                stage="reconciliation", code="MISMATCH", message=str(exc)
            ).model_dump()
        )
        return None, diagnostics, original


def execute(operation, project, scratch, document, request, stamp):
    doc = FlowsheetDocument.model_validate(document)
    req, output = OPERATIONS[operation]
    body = req.model_validate(request)
    m = build_model(doc, project)
    units = {
        b.local_name: b
        for b in m.fs.component_data_objects(pyo.Block, descend_into=False)
        if isinstance(b, UnitModelBlockData)
    }
    fixed = fixed_specs(m, doc)
    if operation == "packages":
        return output(
            **stamp,
            costing=doc.costing,
            indices=indices(),
            targets=targets(m, fixed),
            packages=[probe(p, project, units)[0] for p in get_args(PackageId)],
        )
    costing = body.costing or doc.costing
    if not costing:
        raise ValueError("No saved or draft costing")
    spec = costing.model_dump()
    info, handles = probe(costing.package, project, units)
    if not handles:
        raise ValueError(info["reason"])
    allowed = {method["id"]: method["unit_ids"] for method in info["methods"]}
    for unit_id, mapping in costing.units.items():
        if unit_id not in allowed.get(mapping.method, ()):
            raise ValueError(f"Incompatible method {mapping.method} on {unit_id}")
    prepare(m, spec, handles[1], solved=False)
    rates(m, spec, validate_only=True)
    if operation == "save":
        return output(**stamp, costing=costing)
    runtime = SolverRuntime(scratch)
    native, diagnostics, partial = solve(m, doc, spec, handles, runtime, units)
    report = ledger(
        spec,
        native or partial,
        failure=diagnostics[-1]["message"] if native is None else None,
    )
    base = dict(**stamp, costing=spec, diagnostics=diagnostics, **report)
    if operation == "evaluate":
        return output(**base)

    def resolve(draft, changes):
        case = doc.model_copy(deep=True)
        for path, value in changes.items():
            item = fixed[path]
            variable = find_target(m, path)
            x = (
                value
                if not item.units
                else pyo.units.convert_value(
                    value,
                    from_units=parse_units(item.units),
                    to_units=pyo.units.get_units(variable),
                )
            )
            if (variable.lb is not None and x < variable.lb) or (
                variable.ub is not None and x > variable.ub
            ):
                raise ValueError(f"{path} violates bounds {variable.bounds} at {x}")
            for s in reversed(case.specs):
                if s.op == "set_spec" and s.target == path:
                    s.value = value
                    break
        rebuilt = build_model(case, project, hooks=m._studio_hooks)
        return solve(rebuilt, case, draft, handles, runtime, units)[:2]

    return output(
        **study(body, base, native, {k: v.value for k, v in fixed.items()}, resolve)
    )


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    payload = json.loads((folder / "input.json").read_text())
    try:
        result = execute(**payload, scratch=folder)
        encoded = result.model_dump_json()
    except (ValueError, TypeError, KeyError, AttributeError, UnitsError) as exc:
        encoded = json.dumps(
            {"error": dict(code="VALIDATION_ERROR", message=str(exc), field="costing")}
        )
    (folder / "output.json").write_text(encoded)
