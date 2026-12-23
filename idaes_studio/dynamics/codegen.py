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
"""Render both model shells and the same numerical functions used by the worker."""

import ast
from inspect import getsource

from ..adapters.introspect import _number, equation_values
from ..recovery.verify import _rounding, bound_violations, free_variables, residuals
from ..workspace.codegen import _Expressions, _topology, generate_python
from ..workspace.units_parse import render_units
from . import core, verify
from .engine import plant_document, unit_names


def _numerics(module):
    """Include public-library imports and functions, resolving local imports here."""
    source = getsource(module)
    return "\n\n".join(
        ast.get_source_segment(source, node)
        for node in ast.parse(source).body
        if isinstance(node, (ast.Import, ast.FunctionDef))
        or isinstance(node, ast.ImportFrom)
        and not node.level
    )


def generate_dynamic_python(doc, project_root):
    steady = doc.model_copy(update={"dynamic": None})
    source = generate_python(steady, project_root=project_root)
    plan = doc.dynamic.model_dump()
    specs = doc.model_dump()["specs"]
    units = ", ".join(
        f"{k!r}: {render_units(k)}" for k in sorted(set(unit_names([plan, specs])))
    )
    # The two shells have identical declarations and imports. The dynamic
    # shell only changes unit flags. Keep helper definitions in the first.
    topology = "\n    ".join(_topology(plant_document(doc), _Expressions()))
    helpers = "\n".join(
        map(
            getsource,
            (
                _number,
                equation_values,
                free_variables,
                bound_violations,
                _rounding,
                residuals,
            ),
        )
    )
    return (
        source
        + f"""

import math
from math import inf, isfinite
from sys import float_info
from pyomo.environ import Constraint, Var, value
from idaes.core.scaling import get_scaling_factor
from idaes.core.scaling.nominal_value_tools import NominalValueExtractionVisitor

{helpers}
{_numerics(verify)}
{_numerics(core)}


def build_dynamic():
    if hooks is not None and any(hasattr(hooks, name) for name in ("build_model", "post_build", "custom_constraints", "custom_scaling", "custom_init", "objective")):
        raise ValueError("Project hooks lack a dynamic equivalent")
    m = pyo.ConcreteModel()
    m.fs = fs = FlowsheetBlock(dynamic=True, time_set=[{plan["t_start"]!r}, {plan["t_end"]!r}],
                               time_units={render_units(plan["time_units"])})
    {topology}
    pyo.TransformationFactory("network.expand_arcs").apply_to(m)
    return m


if __name__ == "__main__":
    check_steady(m)
    plan = {plan!r}
    dynamic_model = build_dynamic()
    prepared = prepare(dynamic_model, m, plan, {specs!r}, {{{units}}})
    trajectory = simulate(dynamic_model, m, plan, prepared, Ipopt(),
                          lambda stage, data: None, monotonic()+600)
"""
    )
