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
import pyomo.environ as pyo
import pytest
from idaes.core import FlowsheetBlock
from idaes.core.solvers import get_solver
from idaes.core.util.model_statistics import degrees_of_freedom
from idaes.models.properties.modular_properties.base.generic_property import (
    GenericParameterBlock,
)
from idaes.models.unit_models import Heater
from pyomo.environ import value
from pyomo.util.check_units import assert_units_consistent

from idaes_studio.databank.expand import type_id
from idaes_studio.workspace import (
    FlowsheetDocument,
    compute_struct_hash,
    dump_flowsheet,
    generate_python,
    load_flowsheet,
    resolve_config,
)
from idaes_studio.workspace.resolver import split_ref


@pytest.mark.integration
@pytest.mark.solver
def test_balance(solved):
    check_balance(*solved)


@pytest.mark.integration
@pytest.mark.solver
def test_atmospheric_flash(atmospheric_flash):
    check_balance(*atmospheric_flash)


def check_balance(method, m):
    unit = m.fs.process
    incoming = unit.control_volume.properties_in[0]
    outgoing = unit.control_volume.properties_out[0]

    def enthalpy(s):
        return value(sum(s.get_enthalpy_flow_terms(p) for p in s.phase_list))

    def flow(s, k):
        return value(sum(s.get_material_flow_terms(p, k) for p in s.phase_list))

    mass = max(
        abs(flow(incoming, k) - flow(outgoing, k)) / flow(incoming, k)
        for k in incoming.component_list
    )
    energy = abs(
        enthalpy(outgoing) - enthalpy(incoming) - value(unit.heat_duty[0])
    ) / abs(enthalpy(incoming))
    print("BALANCE", method, mass, energy, value(outgoing.temperature))
    assert mass < 1e-8
    assert energy < 1e-6


@pytest.mark.component
@pytest.mark.solver
@pytest.mark.parametrize("method", ["ideal", "nrtl", "uniquac"])
def test_noncondensable(method):
    spec = dict(method=method, components=["benzene", "toluene", "nitrogen"])
    m = pyo.ConcreteModel()
    m.props = GenericParameterBlock(**resolve_config({"$databank": spec}))
    m.states = m.props.build_state_block([0], defined_state=True)
    s = m.states[0]
    assert ("Liq", "nitrogen") not in s.phase_component_set
    assert ("Vap", "nitrogen") in s.phase_component_set
    s.temperature.fix(350)
    s.flow_mol.fix(10)
    s.pressure.fix(101325)
    for k, x in zip(spec["components"], (0.45, 0.45, 0.1)):
        s.mole_frac_comp[k].fix(x)
    assert degrees_of_freedom(m) == 0
    assert_units_consistent(m)
    m.states.initialize()
    assert value(
        s.phase_frac["Vap"] * s.mole_frac_phase_comp["Vap", "nitrogen"]
    ) == pytest.approx(0.1, abs=1e-7)


@pytest.mark.component
@pytest.mark.parametrize(
    "state,flow",
    [("FcTP", "flow_mol_comp"), ("FpcTP", "flow_mol_phase_comp"), ("FPhx", "flow_mol")],
)
def test_state_definitions(state, flow):
    spec = dict(method="ideal", components=["benzene", "toluene"], state=state)
    config = resolve_config({"$databank": spec})
    assert flow in config["state_bounds"]
    m = pyo.ConcreteModel()
    m.props = GenericParameterBlock(**config)
    m.states = m.props.build_state_block([0], defined_state=True)
    assert hasattr(m.states[0], flow)
    if state == "FPhx":
        assert m.states[0].enth_mol.lb < 50170 < 82880 < m.states[0].enth_mol.ub


def document(spec):
    return FlowsheetDocument(
        property_packages={
            "thermo": dict(type_id=type_id("nrtl"), config={"$databank": spec})
        }
    )


@pytest.mark.unit
def test_roundtrip():
    pair = ["water", "ethanol"]
    doc = document(
        dict(method="nrtl", components=pair, bips=[dict(pair=pair, b_ij=13)])
    )
    loaded = load_flowsheet(dump_flowsheet(doc))
    assert loaded == doc
    loaded.property_packages["thermo"].config["$databank"]["bips"][0]["b_ij"] = 14
    assert compute_struct_hash(loaded) != compute_struct_hash(doc)


@pytest.mark.unit
@pytest.mark.parametrize(
    "extra",
    [
        {"method": "os:system"},
        {"components": ["os:system"]},
        {"$ref": "os:system"},
        {"state": "os:system"},
        {"bounds": {"$ref": "idaes.core:Component"}},
    ],
)
def test_closed_directive(extra):
    spec = {"method": "ideal", "components": ["water"], **extra}
    with pytest.raises(ValueError):
        resolve_config({"$databank": spec})
    with pytest.raises(ValueError):
        generate_python(document(spec))
    with pytest.raises(ValueError):
        split_ref("idaes_studio.databank.eos_activity:NRTL")


@pytest.mark.component
@pytest.mark.solver
def test_cubic_without_vapor_pressure():
    # The cubic state equations require no vapor-pressure fit. For two-phase
    # initialization IDAES separately estimates bubble and dew points with it.
    spec = {
        "method": "peng_robinson",
        "components": ["hydrogen", "methane"],
        "phases": "V",
    }
    config = resolve_config({"$databank": spec})
    assert "pressure_sat_comp" not in config["components"]["hydrogen"]
    m = pyo.ConcreteModel()
    m.props = GenericParameterBlock(**config)
    m.states = m.props.build_state_block([0], defined_state=True)
    s = m.states[0]
    s.flow_mol.fix(10)
    s.temperature.fix(300)
    s.pressure.fix(101325)
    s.mole_frac_comp.fix(0.5)
    m.states.initialize()
    assert value(s.compress_fact_phase["Vap"]) == pytest.approx(1, abs=0.01)


@pytest.mark.integration
@pytest.mark.solver
@pytest.mark.parametrize(
    "method,components",
    [
        ("ideal", ["benzene", "toluene"]),
        ("nrtl", ["ethanol", "water"]),
    ],
)
def test_liquid_heater(method, components):
    spec = dict(method=method, components=components, phases="L", state="FPhx")
    m = pyo.ConcreteModel()
    m.fs = FlowsheetBlock(dynamic=False)
    m.fs.props = GenericParameterBlock(**resolve_config({"$databank": spec}))
    unit = m.fs.heater = Heater(property_package=m.fs.props)
    feed = unit.control_volume.properties_in[0]
    outlet = unit.control_volume.properties_out[0]
    feed.flow_mol.fix(10)
    feed.pressure.fix(101325)
    feed.mole_frac_comp.fix(0.5)
    feed.temperature.set_value(300)
    for k in components:
        feed.mole_frac_phase_comp["Liq", k].set_value(0.5)
    feed.enth_mol.fix(value(feed.enth_mol_phase["Liq"]))
    unit.heat_duty.fix(10000)
    assert degrees_of_freedom(m) == 0
    unit.initialize()
    pyo.assert_optimal_termination(get_solver().solve(m))
    print(
        "HEATER",
        method,
        value(feed.enth_mol),
        value(feed.temperature),
        value(outlet.temperature),
    )
    assert value(feed.temperature) == pytest.approx(300, abs=1e-6)
    assert value(outlet.temperature) > 300
    assert value(outlet.enth_mol - feed.enth_mol) == pytest.approx(1000)
