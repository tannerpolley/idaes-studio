#################################################################################
# The Institute for the Design of Advanced Energy Systems Integrated Platform
# Framework (IDAES IP) was produced under the DOE Institute for the
# Design of Advanced Energy Systems (IDAES).
#
# Copyright (c) 2018-2026 by the software owners: The Regents of the
# University of California, through Lawrence Berkeley National Laboratory,
# National Technology & Engineering Solutions of Sandia, LLC, Carnegie Mellon
# University, West Virginia University Research Corporation, et al.
# All rights reserved.  Please see the files COPYRIGHT.md and LICENSE.md
# for full copyright and license information.
#################################################################################
"""Generate explicit, editable IDAES Python without a Studio runtime dependency."""

from inspect import getsource
import os
from pathlib import Path
import subprocess
import sys

from ..contracts.mcp_io import ExportPythonOutput
from ..costing.codegen import check_export, render_costing
from ..distillation.codegen_support import column_reference, render_column
from .project import atomic_write_text, project_path
from .resolver import _checked_ref, _merge, directive, split_ref
from .schema import FlowsheetDocument, is_acyclic, load_flowsheet
from .units_parse import render_units


class _Expressions:
    """Emit only checked names and operators. Quote all data as Python literals."""

    def __init__(self):
        self.imports = set()
        self.preamble = {}
        self.local = set()
        self.merge = False
        self.check_refs = False

    def reference(self, ref):
        if ref == "distillation:TrayColumn":
            return render_column(self)
        module, attr = split_ref(ref)
        self.imports.add(f"import {module}")
        return f"{module}.{attr}"

    def config(self, value):
        if isinstance(value, list):
            return "[" + ", ".join(map(self.config, value)) + "]"
        if not isinstance(value, dict):
            return repr(value)
        tag = directive(value)
        if tag == "$units":
            return render_units(value[tag])
        if tag == "$q":
            number, units = value[tag]
            return f"({number!r}, {render_units(units)})"
        if tag == "$databank":
            from .databank_codegen import render_databank

            return render_databank(self, value[tag])
        if tag == "$ref":
            ref = value[tag]
            if ref in self.local:
                expr = f"fs.{ref}"
            else:
                self.check_refs = True
                expr = f"_checked_ref({self.reference(ref)})"
            if "$override" in value:
                self.merge = True
                expr = f"_merge({expr}, {self.config(value['$override'])})"
            return expr
        return (
            "{"
            + ", ".join(f"{key!r}: {self.config(item)}" for key, item in value.items())
            + "}"
        )


def _target(name):
    return f"fs.find_component({name.removeprefix('fs.')!r})"


def _number(target, value, units):
    if value is None or units is None:
        return repr(value)
    return (
        f"u.convert_value({value!r}, from_units={render_units(units)}, "
        f"to_units=u.get_units({target}))"
    )


def _specs(doc):
    for spec in doc.specs:
        target = _target(spec.target)
        if spec.op == "set_spec":
            value = _number(target, spec.value, spec.units)
            if spec.fixed:
                yield f"{target}.fix({value})"
            else:
                yield f"{target}.set_value({value})"
                yield f"{target}.unfix()"
        elif spec.op == "unfix_spec":
            yield f"{target}.unfix()"
        elif spec.op == "set_bounds":
            yield f"{target}.setlb({_number(target, spec.lb, spec.units)})"
            yield f"{target}.setub({_number(target, spec.ub, spec.units)})"
        elif spec.op == "scale_spec":
            yield f"set_scaling_factor({target}, {spec.factor!r}, overwrite=True)"


def _optimization(opt):
    yield "m.dual = pyo.Suffix(direction=pyo.Suffix.IMPORT)"
    for target in opt.decisions:
        yield f"{_target(target)}.unfix()"
    for item in opt.inequalities:
        target = _target(item.target)
        limit = _number(target, item.value, item.units)
        yield f"fs.{item.name} = pyo.Constraint(expr={target} {item.sense} {limit})"
    objective = opt.objective
    expr = (
        _target(objective.target)
        if objective and objective.target
        else "hooks.objective(m)"
    )
    sense = objective.sense if objective else "minimize"
    yield f"m.objective = pyo.Objective(expr={expr}, sense=pyo.{sense})"


def _connected_units(doc):
    """Match the kernel, which initializes an acyclic network in flow order."""
    edges = [
        [end.removeprefix("fs.").split(".") for end in (arc.source, arc.destination)]
        for arc in doc.arcs.values()
    ]
    if doc.initialization.get("targets") or any(
        len(end) != 2 or end[0] not in doc.units for edge in edges for end in edge
    ):
        return set()
    edges = [[end[0] for end in edge] for edge in edges]
    return {name for edge in edges for name in edge} if is_acyclic(edges) else set()


def _topology(doc, expr):
    body = []
    for section in (doc.property_packages, doc.reaction_packages, doc.units):
        for name, block in section.items():
            cls = expr.reference(block.type_id)
            body.append(f"fs.{name} = _block({cls}, {expr.config(block.config)})")
            expr.local.add(name)
    for name, arc in doc.arcs.items():
        body.append(
            f"fs.{name} = Arc(source={_target(arc.source)}, "
            f"destination={_target(arc.destination)})"
        )
    return body


def generate_python(doc: FlowsheetDocument, *, project_root=".") -> str:
    """Render an executable script. The path to optional project code is relative."""
    # Callers may have edited a mutable model since it was loaded.
    doc = FlowsheetDocument.model_validate(doc.model_dump())
    if doc.dynamic is not None:
        from ..dynamics.codegen import generate_dynamic_python

        return generate_dynamic_python(doc, project_root)
    expr = _Expressions()
    body = ["m = pyo.ConcreteModel()", "m.fs = fs = FlowsheetBlock(dynamic=False)"]
    body.extend(_topology(doc, expr))
    body.extend(
        [
            'pyo.TransformationFactory("network.expand_arcs").apply_to(m)',
            'if hasattr(hooks, "post_build"):',
            "    hooks.post_build(m)",
            'if hasattr(hooks, "custom_constraints"):',
            "    hooks.custom_constraints(m)",
            *_specs(doc),
        ]
    )
    strategy = doc.initialization.get("strategy", "auto")
    connected = _connected_units(doc) if strategy == "auto" else set()
    if strategy == "hook":
        body.append("hooks.custom_init(m)")
    else:
        if strategy == "auto":
            body.extend(
                [
                    'if hasattr(hooks, "custom_init"):',
                    "    hooks.custom_init(m)",
                    "else:",
                ]
            )
        indent = "    " if strategy == "auto" else ""
        targets = doc.initialization.get("targets") or list(doc.units)
        if connected or strategy == "sequential":
            expr.imports.add("from pyomo.network import SequentialDecomposition")
            chosen = [name.removeprefix("fs.") for name in targets]
            body.extend(
                [
                    f"{indent}sequence = SequentialDecomposition("
                    "tear_method='Wegstein', select_tear_method='heuristic')",
                    f"{indent}sequence.run(m, lambda unit: unit.initialize() "
                    f"if unit.local_name in {chosen!r} else None)",
                ]
            )
            # Units without connections still need their own initialization.
            targets = [k for k in targets if connected and k not in connected]
        if targets:
            options = (
                doc.initialization.get("options", {}) if strategy == "legacy" else {}
            )
            arguments = f"**{options!r}" if options else ""
            body.append(f"{indent}for name in {targets!r}:")
            body.append(f"{indent}    fs.find_component(name).initialize({arguments})")
        elif not connected and strategy != "sequential":
            body.append(f"{indent}pass")
    body.extend(['if hasattr(hooks, "custom_scaling"):', "    hooks.custom_scaling(m)"])
    if doc.mode == "optimize":
        body.extend(_optimization(doc.optimization))
    body.append("return m")
    options = doc.solver.get(
        "options", {k: v for k, v in doc.solver.items() if k != "name"}
    )
    imports = "\n".join(sorted(expr.imports))
    merge = getsource(_merge) if expr.merge else ""
    checked_ref = getsource(_checked_ref) if expr.check_refs else ""
    statements = "\n    ".join(body)
    costing_defs, costing_call = render_costing(doc)
    scale = check = ""
    if "epcsaft" in expr.preamble:
        from ..adapters.pipeline import SCALING_LIMITS

        scale = f"    scale(m, **{SCALING_LIMITS!r})\n"
        check = "    check_solution(m)\n"
    return f'''"""Standalone IDAES flowsheet. Run with Python and IPOPT installed."""

from copy import deepcopy
from pathlib import Path
from types import ModuleType
import sys

import pyomo.environ as pyo
from pyomo.environ import units as u
from pyomo.network import Arc
from pyomo.contrib.solver.solvers.ipopt import Ipopt
from pyomo.contrib.solver.common.results import SolutionStatus
from idaes.core import FlowsheetBlock, ProcessBlock
from idaes.core.scaling import set_scaling_factor

ROOT = Path(__file__).resolve().parent / {str(project_root)!r}
sys.path.insert(0, str(ROOT))
{imports}
hooks = None
if (ROOT / "hooks.py").is_file():
    import hooks


def _block(cls, config):
    if not isinstance(cls, type) or not issubclass(cls, ProcessBlock):
        raise TypeError(f"Expected an IDAES ProcessBlock, got {{cls}}")
    return cls(**config)


{"".join(expr.preamble.values())}{checked_ref}
{merge}
{costing_defs}
def build_model():
    {statements}


def solve(m):
{scale}    solver = Ipopt()
    solver.config.writer_config.linear_presolve = False
    solver.config.solver_options.update({options!r})
    results = solver.solve(m)
    if results.solution_status != SolutionStatus.optimal:
        raise RuntimeError(str(results.termination_condition))
{check}    print("IPOPT:", results.termination_condition)
{costing_call}
    for obj in m.component_data_objects(pyo.Objective, active=True):
        print(obj.name, pyo.value(obj))
    for var in m.component_data_objects(pyo.Var, active=True):
        if not var.fixed and var.value is not None:
            print(var.name, var.value)
    return results


if __name__ == "__main__":
    m = build_model()
    solve(m)
'''


def _verify(path, doc, reference_values):
    # The server can supply solved kernel values. For the CLI check final fixed
    # specifications in their original units, including repeated edits and flips.
    expected = {}
    if reference_values is not None:
        expected = {key: (value, None) for key, value in reference_values.items()}
    else:
        for spec in doc.specs:
            if spec.op == "set_spec" and spec.fixed:
                expected[spec.target] = (spec.value, spec.units)
            elif spec.op in ("unfix_spec", "set_spec"):
                expected.pop(spec.target, None)
        if doc.mode == "optimize":
            for key in doc.optimization.decisions:
                expected.pop(key, None)
    if not expected:
        raise ValueError("Verification needs reference values or fixed specifications")
    checks = []
    for key, (value, units) in expected.items():
        target = _target(key)
        checks.append(f"expected = {_number(target, value, units)}")
        checks.append(
            f"errors.append(abs(pyo.value({target}) - expected) / max(1, abs(expected)))"
        )
    script = """
import runpy, sys
import pyomo.environ as pyo
from pyomo.environ import units as u
fs = runpy.run_path(sys.argv[1], run_name="__main__")["m"].fs
errors = []
""" + "\n".join(checks) + "\nprint(max(errors))"
    run = subprocess.run(
        [sys.executable, "-", str(path)],
        input=script,
        check=True,
        stdout=subprocess.PIPE,
        text=True,
        timeout=600,
    )
    return float(run.stdout.splitlines()[-1])


def export_python(
    project_dir,
    path="export_flowsheet.py",
    verify=False,
    *,
    reference_values: dict[str, float] | None = None,
) -> ExportPythonOutput:
    """Export and optionally compare against solved values, or CLI fixed specs.

    Reference keys are Pyomo component names, with optional fs. prefix.
    Values are in model units. The generated file survives failed checks.
    """
    root = Path(project_dir).resolve()
    target = project_path(root, path)
    relative = target.relative_to(root)
    if (
        target.suffix != ".py"
        or target.name == "hooks.py"
        or relative.parts[0] in {"custom", "snapshots", ".idaes-studio", ".git"}
    ):
        raise ValueError(f"Unsafe export path {path!r}")
    doc = load_flowsheet(project_path(root, "flowsheet.yaml"))
    check_export(doc, root)
    source = generate_python(doc, project_root=os.path.relpath(root, target.parent))
    target.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(target, source)
    if verify and reference_values is None:
        reference_values = column_reference(doc, root)
    error = _verify(target, doc, reference_values) if verify else None
    return ExportPythonOutput(
        path=str(target),
        verified=error < 1e-8 if verify else None,
        max_relative_error=error,
    )
