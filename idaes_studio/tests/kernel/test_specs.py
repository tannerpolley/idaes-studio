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
"""Unit conversion, ordered overrides, mode switches and spec drift."""

import pyomo.environ as pyo
import pytest

pytest.importorskip("fastapi")

from idaes.core.scaling import get_scaling_factor
from idaes.studio.workspace import FlowsheetDocument
from idaes.studio.kernel.builder import build_model
from idaes.studio.kernel.specs import apply_specs, detect_spec_drift


@pytest.mark.unit
def test_ordered_specs_and_mode(tmp_path):
    (tmp_path / "hooks.py").write_text(
        "import pyomo.environ as pyo\n"
        "def post_build(m):\n"
        "    m.fs.p = pyo.Var(units=pyo.units.Pa, bounds=(1,None), initialize=2)\n"
        "def objective(m):\n"
        "    return m.fs.p**2\n"
    )
    doc = FlowsheetDocument(
        specs=[
            dict(target="p", value=99),
            dict(op="unfix_spec", target="p"),
            dict(target="fs.p", value=3, units="kPa"),
            dict(op="set_bounds", target="p", lb=1, ub=5, units="kPa"),
            dict(op="scale_spec", target="p", factor=0.001),
        ],
        optimization=dict(
            objective=dict(sense="maximize"),
            decisions=["p"],
            inequalities=[
                dict(name="limit", target="p", sense="<=", value=4, units="kPa")
            ],
        ),
    )
    m = build_model(doc, tmp_path)
    p = m.fs.p
    assert p.fixed and p.value == 3000 and p.bounds == (1000, 5000)
    assert get_scaling_factor(p) == 0.001
    assert detect_spec_drift(m, doc) == []
    doc.mode = "optimize"
    apply_specs(m, doc)
    assert m.fs.p is p and not p.fixed
    assert m.objective.sense == pyo.maximize and pyo.value(m.objective) == 9e6
    assert pyo.value(m.fs.limit.upper) == 4000
    assert m.dual.direction == pyo.Suffix.IMPORT
    p.set_value(3500)
    assert detect_spec_drift(m, doc) == []
    doc.mode = "simulate"
    apply_specs(m, doc)
    assert p.fixed and p.value == 3000
    assert not list(m.component_objects(pyo.Objective))
    assert m.fs.component("limit") is None and m.component("dual") is None
    apply_specs(m, FlowsheetDocument())
    assert not p.fixed and p.bounds == (1, None) and get_scaling_factor(p) is None


@pytest.mark.unit
def test_target_objective_and_drift(tmp_path):
    (tmp_path / "hooks.py").write_text(
        "import pyomo.environ as pyo\ndef post_build(m):\n    m.fs.x = pyo.Var()\n"
    )
    doc = FlowsheetDocument(
        mode="optimize",
        specs=[dict(target="x", value=3)],
        optimization=dict(objective=dict(target="x")),
    )
    model = build_model(doc, tmp_path)
    assert pyo.value(model.objective) == 3
    model.fs.x.unfix()
    assert detect_spec_drift(model, doc) == [
        dict(target="fs.x", field="fixed", expected=True, actual=False)
    ]
