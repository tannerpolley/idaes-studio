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
"""Physical and numerical guardrails on the guided scaling stage."""

import pyomo.environ as pyo
import pytest
from idaes.core import FlowsheetBlock
from idaes.core.scaling import get_scaling_factor, set_scaling_factor
from idaes.models.flowsheets.demo_flowsheet import build_flowsheet, set_dof
from idaes.models.properties.modular_properties.base.generic_property import (
    GenericParameterBlock,
)
from idaes.models.unit_models import Feed

from idaes_studio.examples.hda_membrane.custom import gas
from idaes_studio.recovery import scaling
from idaes_studio.recovery.verify import verify

pytestmark = pytest.mark.component


def test_vapor_only_precheck(monkeypatch):
    m = pyo.ConcreteModel()
    m.fs = FlowsheetBlock(dynamic=False)
    m.fs.gas = GenericParameterBlock(**gas)
    m.fs.feed = Feed(property_package=m.fs.gas)

    def forbidden(*args, **kwargs):
        pytest.fail("A vapor-only component reached the unit scaler")

    monkeypatch.setattr(m.fs.feed.default_scaler, "scale_model", forbidden)
    result = scaling.apply_guarded_scaling(m, None)
    assert result.units_skipped[0].reason_code == "vapor_only_phase_equilibrium"
    assert [
        (h.unit_id, h.count)
        for h in result.hazards
        if h.code == "vapor_only_phase_equilibrium"
    ] == [("feed", 2)]


def test_non_modular_btx_vle_runs_unit_scalers():
    m = build_flowsheet()
    set_dof(m)
    result = scaling.apply_guarded_scaling(m, None)
    assert not any(h.code == "vapor_only_phase_equilibrium" for h in result.hazards)
    assert not any(
        item.reason_code == "vapor_only_phase_equilibrium"
        for item in result.units_skipped
    )
    assert {"M01", "H02", "F03"} <= set(result.units_scaled)


def test_inequality_first():
    m = pyo.ConcreteModel()
    m.x = pyo.Var(initialize=2)
    m.y = pyo.Var(initialize=3)
    m.limit = pyo.Constraint(expr=100 * m.x <= 300)
    m.a = pyo.Constraint(expr=3 * m.x + 4 * m.y == 18)
    m.b = pyo.Constraint(expr=2 * m.y == 6)
    result = scaling.apply_guarded_scaling(m, None)
    assert m.limit.active and get_scaling_factor(m.limit) > 0
    assert any(h.code == "mixed_inequality_jacobian" for h in result.hazards)
    assert get_scaling_factor(m.a) == pytest.approx(
        1 / ((3 * 2) ** 2 + (4 * 3) ** 2) ** 0.5
    )
    assert get_scaling_factor(m.b) == pytest.approx(1 / 6)


def test_missing_tiny_and_existing():
    m = pyo.ConcreteModel()
    m.x = pyo.Var(
        [1, 2, 3, 4], initialize={1: 0, 2: 1e-14, 3: None, 4: 0}, bounds=(-3, 4)
    )
    set_scaling_factor(m.x[4], 7)
    m.eq = pyo.Constraint(expr=m.x[1] == 0)
    result = scaling.apply_guarded_scaling(m, None)
    assert result.mechanism == "legacy_present"
    assert [get_scaling_factor(v) for v in m.x.values()] == [0.25, 0.25, 0.25, 7]
    assert {h.code: h.count for h in result.hazards} == {
        "tiny_reference_value": 3,
        "jacobian_unavailable": 1,
    }
    assert get_scaling_factor(m.eq) is None


@pytest.mark.parametrize("condition", [101, float("inf")])
def test_revert(monkeypatch, condition):
    m = pyo.ConcreteModel()
    m.x = pyo.Var(initialize=2)
    m.eq = pyo.Constraint(expr=m.x == 3)
    set_scaling_factor(m.x, 7)
    measurements = iter([10, condition])
    monkeypatch.setattr(scaling, "jacobian_cond", lambda *a, **kw: next(measurements))
    result = scaling.apply_guarded_scaling(m, None)
    assert result.reverted and result.hazards[-1].code == "condition_worsened"
    assert get_scaling_factor(m.x) == 7 and get_scaling_factor(m.eq) is None


def test_relative_gate_and_bounds():
    m = pyo.ConcreteModel()
    m.x = pyo.Var(initialize=1e7 + 1e-4)
    m.eq = pyo.Constraint(expr=m.x == 1e7)
    set_scaling_factor(m.eq, 1e-7)
    check = verify(m, 1e-8)
    assert check.passed and check.max_unscaled_residual > 1e-8
    m.x.setub(1e7)
    assert not verify(m, 1e-8).passed
    m.x.setub(None)
    m.y = pyo.Var(initialize=0.01)
    m.small = pyo.Constraint(expr=m.y <= 0)
    set_scaling_factor(m.small, 1e-8)
    check = verify(m, 1e-8)
    assert not check.passed and check.max_scaled_residual < 1e-8


def test_hook_preserves_existing_and_unit_filter():
    from types import SimpleNamespace

    m = pyo.ConcreteModel()
    m.a = pyo.Block()
    m.b = pyo.Block()
    for block in (m.a, m.b):
        block.x = pyo.Var(initialize=4)
        block.c = pyo.Constraint(expr=block.x == 5)
    set_scaling_factor(m.a.x, 7)

    def hook(model):
        set_scaling_factor(model.a.x, 3, overwrite=True)
        set_scaling_factor(model.b.x, 11)

    hooks = SimpleNamespace(custom_scaling=hook)
    scaling.apply_guarded_scaling(m, None, hooks=hooks, units=["a"])
    assert get_scaling_factor(m.a.c) is not None
    assert get_scaling_factor(m.b.x) is None and get_scaling_factor(m.b.c) is None
    scaling.apply_guarded_scaling(m, None, hooks=hooks)
    assert get_scaling_factor(m.a.x) == 7 and get_scaling_factor(m.b.x) == 11
