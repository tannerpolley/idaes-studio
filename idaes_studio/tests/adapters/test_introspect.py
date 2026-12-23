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
"""Inspection of values, equations, streams and committed projections."""

import gc
import weakref

import pytest
import pyomo.environ as pyo
from pyomo.network import Arc, Port

pytest.importorskip("fastapi")

from idaes.core.scaling.util import set_scaling_factor
from idaes_studio.adapters import introspect
from idaes_studio.adapters.introspect import inspect_model, ProjectionCache


@pytest.mark.unit
def test_variable_details_and_pagination():
    m = pyo.ConcreteModel()
    m.x = pyo.Var([1, 2, 3], initialize=2, bounds=(1, 2), units=pyo.units.K)
    m.x[1].fix()
    m.dual = pyo.Suffix(direction=pyo.Suffix.IMPORT)
    m.dual[m.x[3]] = -5
    set_scaling_factor(m.x[3], 0.5)
    page = inspect_model(
        m, "variables", "full", {"fixed": False}, 1, 1, {"x[3]": "hooks.py:10"}
    )
    assert (page.total, page.offset) == (2, 1)
    (x,) = page.projection.variables
    assert (x.name, x.value, x.units, x.fixed) == ("x[3]", 2, "K", False)
    assert (x.lb, x.ub, x.active_bound, x.scaling_factor) == (1, 2, "ub", 0.5)
    assert (x.origin, x.source) == ("code", "hooks.py:10")
    assert page.projection.topology["variable_duals"] == {"x[3]": -5}


@pytest.mark.unit
def test_equations_latex_and_residuals(monkeypatch):
    m = pyo.ConcreteModel()
    m.x = pyo.Var(initialize=3)
    m.eq = pyo.Constraint(expr=m.x**2 == 4)
    m.dual = pyo.Suffix(direction=pyo.Suffix.IMPORT)
    m.dual[m.eq] = -1
    m.range = pyo.Constraint(expr=pyo.inequality(1, m.x, 4))
    m.big = pyo.Constraint(expr=sum(m.x for _ in range(2100)) == 1)
    view = inspect_model(m, "equations", "full", limit=2).projection
    eq, interval = view.equations
    assert eq.residual == 5 and eq.dual == -1 and eq.lb == eq.ub == 4
    assert view.topology["equation_bodies"]["eq"] == 9
    assert "^{2}" in eq.latex and "=" in eq.latex and not eq.latex_truncated
    assert interval.residual == 0 and interval.latex.count(r"\le") == 2
    monkeypatch.setattr(
        introspect,
        "to_latex",
        lambda expr: pytest.fail("symbolic work on a large tree"),
    )
    (big,) = inspect_model(m, "equations", "full", offset=2).projection.equations
    assert big.latex_truncated and "2000" in big.latex
    assert big.residual == 6299


@pytest.mark.unit
def test_arc_ports_and_projection_cache():
    m = pyo.ConcreteModel()
    m.fs = pyo.Block()
    for name in ("feed", "sink"):
        unit = pyo.Block()
        setattr(m.fs, name, unit)
        unit.flow_mol = pyo.Var([0], initialize=2, units=pyo.units.mol / pyo.units.s)
        unit.temperature = pyo.Var([0], initialize=300, units=pyo.units.K)
        unit.mole_frac_comp = pyo.Var([0], ["A", "B"], initialize=0.5)
        unit.p = Port(
            initialize={
                k: getattr(unit, k)
                for k in ("flow_mol", "temperature", "mole_frac_comp")
            }
        )
    m.fs.link = Arc(source=m.fs.feed.p, destination=m.fs.sink.p)
    m.fs.feed.spec = pyo.Constraint(expr=m.fs.feed.flow_mol[0] == 3)
    m.profit = pyo.Objective(expr=10 * m.fs.feed.flow_mol[0])
    cache = ProjectionCache.capture(m, rev=3, state_seq=7, struct_hash="abc")
    m.fs.feed.flow_mol[0].set_value(5)
    view = cache.read(stale_while_running=True)
    assert view.stale_while_running and (
        view.rev,
        view.state_seq,
        view.struct_hash,
    ) == (3, 7, "abc")
    assert view.topology["kpis"]["profit"] == 20
    assert view.diagnostics.unit_overlays["feed"].max_residual == 1
    assert len(view.streams) == 3
    link = next(s for s in view.streams if s.name == "fs.link")
    assert (link.source, link.destination) == ("fs.feed.p", "fs.sink.p")
    assert link.values["flow_mol"] == 2 and link.values["mole_frac_comp[A]"] == 0.5
    assert link.units["temperature"] == "K"
    view.streams.clear()
    assert len(cache.read().streams) == 3
    assert not cache.read().stale_while_running


@pytest.mark.component
def test_btx_stream_reads_constructed_properties_without_building_more():
    from idaes.core import FlowsheetBlock
    from idaes.models.properties.activity_coeff_models.BTX_activity_coeff_VLE import (
        BTXParameterBlock,
    )
    from idaes.models.unit_models import Mixer

    m = pyo.ConcreteModel()
    m.fs = FlowsheetBlock(dynamic=False)
    m.fs.props = BTXParameterBlock(
        valid_phase=("Liq", "Vap"), activity_coeff_model="Ideal"
    )
    m.fs.M = Mixer(property_package=m.fs.props)
    state = m.fs.M.inlet_1_state[0]
    state.flow_mol.set_value(2)
    state.flow_mol_phase["Vap"].set_value(0.5)
    state.enth_mol_phase["Vap"].set_value(42)
    before = list(state.component_map())
    view = inspect_model(m, "streams", filters={"name": "inlet_1"}).projection
    (stream,) = view.streams
    assert stream.values["vapor_frac"] == 0.25
    assert stream.values["enth_mol_phase[Vap]"] == 42
    assert stream.units["pressure"] == "Pa"
    assert list(state.component_map()) == before
    topology = inspect_model(m).projection.topology
    assert topology["units"]["M"]["type_id"] == "idaes.models.unit_models.mixer:Mixer"


@pytest.mark.unit
def test_component_flows_and_phase_enthalpies_are_read_only():
    m = pyo.ConcreteModel()
    m.flow_mol_comp = pyo.Var(
        ["A", "B"], initialize={"A": 1, "B": 3}, units=pyo.units.mol / pyo.units.s
    )
    m.enth_mol_phase = pyo.Var(
        ["Liq", "Vap"],
        initialize={"Liq": -20, "Vap": 40},
        units=pyo.units.J / pyo.units.mol,
    )
    m.port = Port(initialize={"flow_mol_comp": m.flow_mol_comp})
    before = list(m.component_map())
    stream = introspect._stream(m.port)
    assert list(m.component_map()) == before
    assert stream.values["flow_mol"] == 4
    assert stream.units["flow_mol"] == stream.units["flow_mol_comp[A]"]
    assert stream.values["mole_frac_comp[B]"] == 0.75
    assert stream.units["mole_frac_comp[B]"] == "dimensionless"
    assert "enth_mol" not in stream.values

    m.phase_frac = pyo.Var(["Liq", "Vap"], initialize={"Liq": 0.75, "Vap": 0.25})
    m.flow_mol_comp["A"].set_value(0)
    m.flow_mol_comp["B"].set_value(0)
    stream = introspect._stream(m.port)
    assert stream.values["flow_mol"] == 0
    assert "mole_frac_comp[A]" not in stream.values
    assert stream.values["enth_mol"] == -5
    assert stream.units["enth_mol"] == stream.units["enth_mol_phase[Liq]"]


@pytest.mark.unit
def test_single_phase_enthalpy_without_phase_fraction():
    m = pyo.ConcreteModel()
    m.enth_mol_phase = pyo.Var(["Vap"], initialize=125)
    m.port = Port(initialize={"enth_mol_phase": m.enth_mol_phase})
    assert introspect._stream(m.port).values["enth_mol"] == 125
    m.enth_mol = pyo.Var(initialize=123)
    assert introspect._stream(m.port).values["enth_mol"] == 123


@pytest.mark.unit
def test_variable_incidence_replaced_constraint():
    m = pyo.ConcreteModel()
    m.x = pyo.Var()
    m.y = pyo.Var()
    m.balance = pyo.Constraint(expr=m.x == 1)
    assert introspect.variable_incidence(m)[m.x] == ["balance"]
    original = weakref.ref(m.balance)
    m.del_component("balance")
    gc.collect()
    assert original() is not None  # Its cached id must remain reserved.
    m.balance = pyo.Constraint(expr=m.y == 1)
    incidence = introspect.variable_incidence(m)
    assert m.x not in incidence
    assert incidence[m.y] == ["balance"]


@pytest.mark.unit
def test_full_incidence_ownership_and_filters():
    from idaes.core import FlowsheetBlock, UnitModelBlock

    m = pyo.ConcreteModel()
    m.fs = FlowsheetBlock(dynamic=False)
    m.fs.R101 = UnitModelBlock()
    u = m.fs.R101
    u.inner = pyo.Block()
    u.inner.x = x = pyo.Var(initialize=1, bounds=(1, 5))
    x.fix()
    u.y = y = pyo.Var(initialize=2)
    u.balance = pyo.Constraint(expr=y + x + y == 5)
    u.limit = pyo.Constraint(expr=x <= 0)
    summary = inspect_model(m, "all").projection
    assert all(v.equations is None and v.unit is None for v in summary.variables)
    assert all(e.variables is None and e.unit is None for e in summary.equations)
    full = inspect_model(m, "all", "full").projection
    assert all(row.unit == "R101" for row in full.variables + full.equations)
    assert full.equations[0].variables == [y.name, x.name]
    for eq in full.equations:
        for var in full.variables:
            assert (eq.name in var.equations) == (var.name in eq.variables)
    for flag, expected in [(True, x), (False, y)]:
        page = inspect_model(m, "variables", filters={"at_bound": flag})
        assert [v.name for v in page.projection.variables] == [expected.name]
        assert [
            v.name
            for v in summary.variables
            if introspect._matches(v, {"at_bound": flag})
        ] == [expected.name]
    u.limit.deactivate()
    page = inspect_model(m, "variables", "full", {"names": [x.name]})
    (row,) = page.projection.variables
    assert row.name == x.name and row.equations == [u.balance.name]


@pytest.mark.unit
def test_residual_order_before_pagination():
    m = pyo.ConcreteModel()
    m.x = pyo.Var(initialize=1)
    m.y = pyo.Var()
    m.unknown = pyo.Constraint(expr=m.y == 2)
    m.small = pyo.Constraint(expr=m.x == 1)
    m.large = pyo.Constraint(expr=m.x == 10)
    m.larger = pyo.Constraint(expr=m.x == 20)
    filters = {"sort": "residual", "names": ["unknown", "small", "large"]}
    for i, name in enumerate(["large", "small", "unknown"]):
        page = inspect_model(m, "equations", filters=filters, offset=i, limit=1)
        assert page.total == 3 and page.projection.equations[0].name == name


@pytest.mark.unit
def test_failed_external_function_has_no_value():
    def fail(x):
        raise RuntimeError("outside the domain")

    m = pyo.ConcreteModel()
    m.x = pyo.Var(initialize=3)
    m.f = pyo.ExternalFunction(fail)
    m.eq = pyo.Constraint(expr=m.f(m.x) == 4)
    (eq,) = inspect_model(m, "equations").projection.equations
    assert eq.residual is None and eq.name == "eq"
