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
"""Python-built flowsheets share Studio's document and inspection paths."""

import pytest
import pyomo.environ as pyo
from pyomo.network import Port

from idaes.core import FlowsheetBlock
from idaes.models.unit_models import Feed
from idaes_studio.adapters.introspect import _stream, model_dof
from idaes_studio.adapters.manifest import build_manifest
from idaes_studio.kernel.builder import build_model
from idaes_studio.workspace import FlowsheetDocument

HOOKS = """
from pyomo.environ import ConcreteModel
from pyomo.network import Arc
from idaes.core import FlowsheetBlock
from idaes.models.flowsheets.demo_flowsheet import BTXParameterBlock
from idaes.models.unit_models import Feed, Flash

def build_model():
    m = ConcreteModel()
    m.fs = FlowsheetBlock(dynamic=False)
    m.fs.props = BTXParameterBlock()
    m.fs.feed = Feed(property_package=m.fs.props)
    m.fs.flash = Flash(property_package=m.fs.props)
    m.fs.feed.outlet.flow_mol.fix(1)
    m.fs.feed.outlet.mole_frac_comp.fix(0.5)
    m.fs.feed.outlet.temperature.fix(370)
    m.fs.feed.outlet.pressure.fix(101325)
    m.fs.flash.heat_duty.fix(0)
    return m

def post_build(m):
    m.fs.link = Arc(source=m.fs.feed.outlet, destination=m.fs.flash.inlet)
"""


@pytest.mark.component
def test_python_build(tmp_path):
    (tmp_path / "hooks.py").write_text(HOOKS)
    doc = FlowsheetDocument(specs=[dict(target="flash.deltaP[0]", value=0)])
    model = build_model(doc, tmp_path)
    assert model.fs.link.expanded_block is not None
    assert model_dof(model) == 0
    assert model._studio_tracker.origins["fs.feed"]["source"].startswith("hooks.py:")
    manifest = build_manifest(model, doc, 0, "hash")
    feed, flash = manifest.units
    assert (feed.name, flash.name) == ("feed", "flash")
    assert feed.ports[0].direction == "outlet"
    assert {p.name: p.direction for p in flash.ports}["inlet"] == "inlet"
    (package,) = manifest.property_packages
    assert package.used_by == ["feed", "flash"]
    assert {(p.kind, p.eos) for p in package.phases} == {
        ("liquid", "ideal"),
        ("vapor", "ideal"),
    }


@pytest.mark.unit
@pytest.mark.parametrize(
    "source,error",
    [
        ("def build_model(m): pass", ValueError),
        ("def build_model(): return 1", TypeError),
        (
            "from pyomo.environ import ConcreteModel\ndef build_model(): return ConcreteModel()",
            TypeError,
        ),
    ],
)
def test_hook_contract(tmp_path, source, error):
    (tmp_path / "hooks.py").write_text(source)
    with pytest.raises(error, match="build_model"):
        build_model(FlowsheetDocument(), tmp_path)


@pytest.mark.unit
def test_mass_stream():
    m = pyo.ConcreteModel()
    m.flow_mass_phase_comp = pyo.Var(
        ["Vap", "Liq"],
        ["A", "B"],
        initialize=lambda _, p, c: 1 if c == "A" else 3,
        units=pyo.units.kg / pyo.units.s,
    )
    m.temperature = pyo.Expression(expr=300 * pyo.units.K)
    m.outlet = Port()
    m.outlet.add(m.flow_mass_phase_comp)
    before = list(m.component_map())
    stream = _stream(m.outlet)
    assert list(m.component_map()) == before
    assert stream.values["flow_mass"] == 8
    assert stream.units["flow_mass"] == stream.units["flow_mass_phase_comp[Vap,A]"]
    assert stream.values["mass_frac_comp[A]"] == 0.25
    assert sum(
        v for k, v in stream.values.items() if k.startswith("mass_frac_comp[")
    ) == pytest.approx(1, abs=1e-12)
    assert stream.values["temperature"] == 300


@pytest.mark.component
@pytest.mark.parametrize(
    "module,cls,kwargs",
    [
        ("seawater_prop_pack", "SeawaterParameterBlock", {}),
        ("NaCl_prop_pack", "NaClParameterBlock", {}),
        (
            "multicomp_aq_sol_prop_pack",
            "MCASParameterBlock",
            dict(solute_list=["Na_+", "Cl_-"]),
        ),
    ],
)
def test_water_package(module, cls, kwargs):
    props = pytest.importorskip("watertap.property_models." + module)
    m = pyo.ConcreteModel()
    m.fs = FlowsheetBlock(dynamic=False)
    m.fs.props = getattr(props, cls)(**kwargs)
    m.fs.feed = Feed(property_package=m.fs.props)
    (package,) = build_manifest(m, FlowsheetDocument(), 0, "hash").property_packages
    assert [p.kind for p in package.phases] == ["liquid"]
    assert package.used_by == ["feed"]


@pytest.mark.component
def test_iapws_package():
    from idaes.models.properties import iapws95

    if not iapws95.iapws95_available():
        pytest.skip("IAPWS-95 external functions unavailable")
    m = pyo.ConcreteModel()
    m.fs = FlowsheetBlock(dynamic=False)
    m.fs.props = iapws95.Iapws95ParameterBlock(phase_presentation=iapws95.PhaseType.LG)
    m.fs.feed = Feed(property_package=m.fs.props)
    (package,) = build_manifest(m, FlowsheetDocument(), 0, "hash").property_packages
    assert {(p.kind, p.eos) for p in package.phases} == {
        ("liquid", "helmholtz"),
        ("vapor", "helmholtz"),
    }
    assert _stream(m.fs.feed.outlet).values["temperature"] > 0


@pytest.mark.component
def test_document_unit_uses_python_package(tmp_path):
    (tmp_path / "hooks.py").write_text(HOOKS)
    doc = FlowsheetDocument(
        units={
            "added": dict(
                type_id="idaes.models.unit_models.feed:Feed",
                config={"property_package": {"$ref": "props"}},
            )
        }
    )
    model = build_model(doc, tmp_path)
    manifest = build_manifest(model, doc, 0, "hash")
    assert model.fs.added.config.property_package is model.fs.props
    assert set(manifest.property_packages[0].used_by) == {"added", "flash", "feed"}
    assert manifest.units[0].config == {"property_package": "props"}
