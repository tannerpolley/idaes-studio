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
"""Structural and numerical reports, including optional solver-backed checks."""

import pytest
import pyomo.environ as pyo
from pyomo.network import Arc, Port
from pyomo.contrib.pynumero.interfaces.external_grey_box import ExternalGreyBoxBlock
from pyomo.contrib.pynumero.asl import AmplInterface

pytest.importorskip("fastapi")

from idaes.core import LiquidPhase, VaporPhase
from idaes.studio.adapters.diagnostics import run_diagnostics


@pytest.mark.unit
def test_opposing_blocks_even_when_square():
    m = pyo.ConcreteModel()
    m.fs = pyo.Block()
    m.fs.U = u = pyo.Block()
    m.fs.O = o = pyo.Block()
    m.fs.S = s = pyo.Block()
    u.x = pyo.Var(initialize=1)
    u.y = pyo.Var(initialize=2)
    u.balance = pyo.Constraint(expr=u.x + u.y == 3)
    o.z = pyo.Var(bounds=(0, None), initialize=0)
    o.spec1 = pyo.Constraint(expr=o.z == 1)
    o.spec2 = pyo.Constraint(expr=o.z == 2)
    s.w = pyo.Var(initialize=3)
    s.eq = pyo.Constraint(expr=s.w == 3)
    report = run_diagnostics(m, checks=["structural"])
    assert report.dof == 0
    assert set(report.dm.underconstrained[0].variables) == {"fs.U.x", "fs.U.y"}
    assert set(report.dm.overconstrained[0].equations) == {"fs.O.spec1", "fs.O.spec2"}
    assert report.dm.square[0].variables == ["fs.S.w"]
    assert report.dm.well_constrained == report.dm.square
    assert "fs.U.balance" in report.unit_overlays["U"].uc
    assert "fs.O.spec1" in report.unit_overlays["O"].oc
    assert report.unit_overlays["O"].active_bounds == ["fs.O.z"]
    assert report.unit_overlays["O"].max_residual == 2
    assert any("Structural singularity" in w.message for w in report.warnings)


@pytest.mark.unit
def test_expanded_arc_maps_to_pfd_id():
    m = pyo.ConcreteModel()
    m.fs = pyo.Block()
    for name in ("A", "B"):
        unit = pyo.Block()
        setattr(m.fs, name, unit)
        unit.x = pyo.Var(initialize=1)
        unit.p = Port(initialize={"x": unit.x})
    m.fs.S01 = Arc(source=m.fs.A.p, destination=m.fs.B.p)
    pyo.TransformationFactory("network.expand_arcs").apply_to(m)
    report = run_diagnostics(m, checks=["dm"])
    assert report.dof == 1
    assert report.arc_overlays["S01"].uc == ["fs.S01_expanded.x_equality"]
    assert report.unit_overlays["A"].uc == ["fs.A.x"]
    assert report.unit_overlays["B"].uc == ["fs.B.x"]


@pytest.mark.unit
def test_unsupported_grey_box():
    m = pyo.ConcreteModel()
    m.surrogate = ExternalGreyBoxBlock()
    report = run_diagnostics(m)
    assert report.unsupported[0].name == "surrogate"
    assert report.unsupported[0].type_id.endswith(":ExternalGreyBoxBlock")
    assert report.dm is None


@pytest.mark.component
@pytest.mark.skipif(not AmplInterface.available(), reason="PyNumero ASL required")
@pytest.mark.skipif(
    not pyo.SolverFactory("cbc").available(False), reason="CBC required"
)
def test_degenerate_set_and_singular_jacobian():
    m = pyo.ConcreteModel()
    m.x = pyo.Var(initialize=1)
    m.y = pyo.Var(initialize=2)
    m.first = pyo.Constraint(expr=m.x + m.y == 3)
    m.second = pyo.Constraint(expr=2 * m.x + 2 * m.y == 6)
    report = run_diagnostics(
        m, checks=["numerical", "svd", "jacobian_cond", "degeneracy"]
    )
    assert not [w for w in report.warnings if w.code.endswith("_failed")]
    assert any("parallel" in w.message for w in report.warnings)
    assert report.jacobian.singular and report.jacobian.condition_number is None
    assert report.svd.singular_values[0] < 1e-12
    assert set(report.svd.near_singular[0].variables) == {"x", "y"}
    (ids,) = report.degeneracy_sets
    assert set(ids.equations) == {"first", "second"}
    assert abs(ids.multipliers["first"]) > 0
    assert ids.multipliers["first"] + 2 * ids.multipliers["second"] == pytest.approx(0)
    assert report.model_dump_json()


@pytest.mark.component
@pytest.mark.skipif(not AmplInterface.available(), reason="PyNumero ASL required")
def test_vapor_only_dew_is_separate_from_real_bound_warning():
    m = pyo.ConcreteModel()
    m.params = pyo.Block()
    m.params.Vap = VaporPhase()
    m.params.Liq = LiquidPhase()
    m.params.get_phase = m.params.component
    m.phase_component_set = {("Vap", "H2"), ("Vap", "BT"), ("Liq", "BT")}
    m._mole_frac_tdew = pyo.Var(
        ["Vap"], ["Liq"], ["H2", "BT"], initialize=0, bounds=(0, None)
    )
    m.eq = pyo.Constraint(
        ["H2", "BT"], rule=lambda b, j: b._mole_frac_tdew["Vap", "Liq", j] == 0
    )
    report = run_diagnostics(m, checks=["numerical", "jacobian"])
    assert report.jacobian.condition_number == pytest.approx(2)
    assert report.known_benign[0].components == ["_mole_frac_tdew[Vap,Liq,H2]"]
    assert report.warnings[0].components == ["_mole_frac_tdew[Vap,Liq,BT]"]
