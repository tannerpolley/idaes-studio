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
"""Data behind the optimization display: decisions, objective units and prices."""

import asyncio
from contextlib import asynccontextmanager

import pyomo.environ as pyo
import pytest

pytest.importorskip("fastapi")

from idaes_studio.adapters.introspect import inspect_model
from idaes_studio.contracts.kernel_msgs import KernelRequest
from idaes_studio.examples import catalog
from idaes_studio.kernel.session import KernelSession
from idaes_studio.kernel.specs import find_target
from idaes_studio.server.service import StudioError, StudioService
from idaes_studio.workspace import (
    FlowsheetDocument,
    init_project,
    load_flowsheet,
    parse_units,
    save_flowsheet_atomic,
)

HDA = {
    "H101.control_volume.properties_out[0].temperature": (
        "fs.H101.control_volume.properties_out[0.0].temperature"
    ),
    "F101.control_volume.properties_out[0].temperature": (
        "fs.F101.control_volume.properties_out[0.0].temperature"
    ),
    "F101.deltaP[0]": "fs.F101.control_volume.deltaP[0.0]",
    "MEM101.area": "fs.MEM101.area",
    "MEM101.permeate_state[0].pressure": "fs.MEM101.permeate_state[0.0].pressure",
    "S101.split_fraction[0,purge]": "fs.S101.split_fraction[0.0,purge]",
}
HDA_BOUNDS = [
    (770, 835),
    (310, 335),
    (-350000, -50000),
    (2, 35),
    (5e4, 2e5),
    (0.18, 0.5),
]
USD = "million USD/year"
CONTROL = {
    "H.heat_duty[0]": "fs.H.control_volume.heat[0.0]",
    "H.outlet.temperature[0]": "fs.H.control_volume.properties_out[0.0].temperature",
    "S.split_fraction[0,a]": "fs.S.split_fraction[0.0,a]",
}
UNBUILT = "S.a_state[0].enth_mol_phase[Vap]"
UNITS = "idaes.models.unit_models:"
BTX = (
    "idaes.models.properties.activity_coeff_models."
    "BTX_activity_coeff_VLE:BTXParameterBlock"
)


def call(session, method, **params):
    return session.handle(
        KernelRequest(type="request", request_id="test", method=method, params=params)
    )


def patch(session, *ops, **kwargs):
    params = dict(expected_rev=session.rev, ops=list(ops), **kwargs)
    return call(session, "apply_patch", **params)


def hda(path, **optimization):
    init_project(path, template="hda_membrane")
    doc = load_flowsheet(path / "flowsheet.yaml")
    # As saved before the template declared its transfer (#33).
    del doc.canvas["transfers"]
    doc.mode = "optimize"
    data = doc.model_dump()
    data["optimization"].update(optimization)
    save_flowsheet_atomic(path, FlowsheetDocument.model_validate(data))
    return path


@pytest.fixture
def control(studio_project_dir):
    """An ordinary project without hooks: heat a feed and split it."""
    package = {"property_package": {"$ref": "thermo"}}
    save_flowsheet_atomic(
        studio_project_dir,
        FlowsheetDocument(
            property_packages={
                "thermo": dict(
                    type_id=BTX,
                    config=dict(valid_phase="Vap", activity_coeff_model="Ideal"),
                )
            },
            units={
                "F": dict(type_id=UNITS + "Feed", config=package),
                "H": dict(type_id=UNITS + "Heater", config=package),
                "S": dict(
                    type_id=UNITS + "Separator",
                    config=dict(package, outlet_list=["a", "b"]),
                ),
            },
            arcs={
                "s1": dict(source="F.outlet", destination="H.inlet"),
                "s2": dict(source="H.outlet", destination="S.inlet"),
            },
            optimization=dict(
                objective=dict(target="H.heat_duty[0]"),
                decisions=list(CONTROL),
                inequalities=[
                    dict(
                        name="hot",
                        target="H.outlet.temperature[0]",
                        sense=">=",
                        value=360,
                        units="K",
                    )
                ],
            ),
        ),
    )
    return studio_project_dir


@asynccontextmanager
async def studio(project):
    service = StudioService(project, enable_watcher=False)
    try:
        await service.start()
        yield service
    finally:
        await service.close()


def named(targets):
    return {path: {"name": name} for path, name in targets.items()}


def components(model):
    return [(id(c), c.name) for c in model.component_objects()]


@pytest.mark.component
def test_hda_decisions_resolve_in_both_modes(tmp_path):
    session = KernelSession(hda(tmp_path / "hda"))
    for mode in ("optimize", "simulate"):
        if mode == "simulate":
            assert patch(session, dict(op="set_mode", mode=mode)).ok
        view = session.projection
        assert view.mode == mode
        assert view.topology["decision_targets"] == named(HDA)
        assert session.document.optimization.decisions == list(HDA)
        rows = {v.name: v for v in view.variables}
        bounds = [(rows[name].lb, rows[name].ub) for name in HDA.values()]
        assert bounds == [pytest.approx(b) for b in HDA_BOUNDS]
        # Pyomo sees no currency. Only the catalog may supply one.
        assert view.topology["kpi_units"] == (
            {"objective": None} if mode == "optimize" else {}
        )
    saved = load_flowsheet(session.project_dir / "flowsheet.yaml")
    assert saved.optimization.decisions == list(HDA)


@pytest.mark.component
@pytest.mark.parametrize("mode", ["simulate", "optimize"])
def test_ordinary_model_reports_its_own_names_and_units(control, mode):
    session = KernelSession(control)
    if mode == "optimize":
        assert patch(session, dict(op="set_mode", mode=mode)).ok
    view = session.projection
    assert view.topology["decision_targets"] == named(CONTROL)
    rows = {v.name: v for v in view.variables}
    assert set(CONTROL.values()) <= rows.keys()
    if mode == "optimize":
        units = view.topology["kpi_units"]["objective"]
        assert units == rows[CONTROL["H.heat_duty[0]"]].units
        assert pyo.units.convert_value(
            1, from_units=parse_units(units), to_units=pyo.units.W
        ) == pytest.approx(1)
        # The limit row carries units without a full inspection.
        (hot,) = [e for e in view.equations if e.name == "fs.hot"]
        assert (hot.lb, hot.ub, hot.units) == (360, None, "K")
        assert all(e.units is None for e in view.equations if e.lb == e.ub)


@pytest.mark.component
def test_resolution_never_builds_a_property(control):
    doc = load_flowsheet(control / "flowsheet.yaml")
    reasons = {
        UNBUILT: "missing",
        "S.a_state[9].temperature": "missing",
        "S.nothing": "missing",
        "Gone.area": "missing",
        "H.heat_duty[": "missing",
        "H.heat_duty": "ambiguous",
        "S.split_fraction[0,*]": "ambiguous",
        "H": "not_variable",
        "H.outlet": "not_variable",
        "S.a_state[0]": "not_variable",
        "S.a_state": "not_variable",
        "thermo.pressure_critical[benzene]": "not_variable",
    }
    doc.optimization.decisions = [*reasons, "fs.H.heat_duty[0]"]
    save_flowsheet_atomic(control, doc)
    session = KernelSession(control)
    model = session.model
    before = components(model)
    expected = {path: {"reason": reason} for path, reason in reasons.items()}
    expected["fs.H.heat_duty[0]"] = {"name": CONTROL["H.heat_duty[0]"]}
    assert session.projection.topology["decision_targets"] == expected
    view = inspect_model(model, target="topology").projection
    assert view.topology["decision_targets"] == expected
    assert components(model) == before
    # The ordinary lookup does build that property, so the case is a real one.
    clone = model.clone()
    find_target(clone, UNBUILT)
    assert len(components(clone)) > len(before)

    # Once model code has built it, the next projection names it.
    session.allow_exec = True
    code = "fs.S.a_state[0].enth_mol_phase"
    done = call(session, "exec_kernel_python", code=code, commit_mode="keep")
    assert done.ok, done.error
    built = session.projection.topology["decision_targets"][UNBUILT]
    assert built == {"name": "fs.S.a_state[0.0].enth_mol_phase[Vap]"}


@pytest.mark.component
def test_sparse_mixed_and_aliased_names(studio_project_dir):
    (studio_project_dir / "hooks.py").write_text(
        "import pyomo.environ as pyo\n"
        "from idaes.core.util.misc import add_object_reference\n"
        "def post_build(m):\n"
        "    m.fs.v = pyo.Var([0, 1], ['a', 'two words'], [1, 2], dense=False)\n"
        "    m.fs.v[0, 'two words', 2] = 5\n"
        "    m.fs.e = pyo.Expression(expr=m.fs.v[0, 'two words', 2])\n"
        "    m.fs.pipe = pyo.Block()\n"
        "    m.fs.pipe.volume = pyo.Block()\n"
        "    m.fs.pipe.volume.length = pyo.Var()\n"
        # IDAES pipes and reactors name their length and area this way.
        "    add_object_reference(m.fs.pipe, 'length', m.fs.pipe.volume.length)\n"
    )
    decisions = ["v[0.0,'two words',2]", "v[1,a,1]", "e", "pipe.length"]
    save_flowsheet_atomic(
        studio_project_dir, FlowsheetDocument(optimization=dict(decisions=decisions))
    )
    session = KernelSession(studio_project_dir)
    assert len(session.model.fs.v) == 1
    targets = session.projection.topology["decision_targets"]
    assert targets == {
        decisions[0]: {"name": session.model.fs.v[0, "two words", 2].name},
        decisions[1]: {"reason": "missing"},
        decisions[2]: {"reason": "not_variable"},
        decisions[3]: {"name": "fs.pipe.volume.length"},
    }


@pytest.mark.component
@pytest.mark.parametrize("mode", ["simulate", "optimize"])
def test_decision_edits_refresh_the_map(control, mode):
    added = "F.flow_mol[0]"

    async def exercise():
        async with studio(control) as service:

            async def edit(*ops, **kwargs):
                return await service.apply_flowsheet_patch(
                    expected_rev=service.rev, ops=list(ops), **kwargs
                )

            async def targets():
                return (await service.get_projection()).topology["decision_targets"]

            await edit(dict(op="set_mode", mode=mode))
            start = await targets()
            assert start == named(CONTROL)
            more = {**start, added: {"name": "fs.F.properties[0.0].flow_mol"}}
            add = dict(op="add_decision", target=added)
            await edit(add, dry_run=True)
            assert await targets() == start
            await edit(add)
            assert await targets() == more
            with pytest.raises(StudioError):
                await edit(
                    dict(op="remove_decision", target=added),
                    dict(op="set_spec", target="unknown", value=1),
                )
            assert await targets() == more
            await service.snapshot_manage(action="save", name="four")
            await edit(dict(op="remove_decision", target=added))
            assert await targets() == start
            await service.undo()
            assert await targets() == more
            await service.redo()
            assert await targets() == start
            await service.snapshot_manage(action="restore", name="four")
            assert await targets() == start
            view = await service.get_snapshot_projection("four")
            assert view.topology["decision_targets"] == start
            assert view.topology["kpi_units"].get("objective") == (
                "kg*m**2/s**3" if mode == "optimize" else None
            )

    asyncio.run(exercise())


@pytest.mark.component
def test_only_the_shipped_hda_objective_is_in_usd(tmp_path):
    project = hda(tmp_path / "hda")
    hooks = project / "hooks.py"
    shipped = hooks.read_bytes()

    async def exercise():
        async with studio(project) as service:

            async def shown():
                topology = (await service.get_projection()).topology
                return topology["kpi_units"], len(
                    topology["canvas"].get("transfers", ())
                )

            assert await shown() == ({"objective": USD}, 1)
            await service.snapshot_manage(action="save", name="start")
            view = await service.get_snapshot_projection("start")
            assert view.topology["kpi_units"] == {"objective": USD}
            assert view.topology["decision_targets"] == named(HDA)

            async def aim(target):
                op = dict(op="set_objective", target=target, sense="maximize")
                await service.apply_flowsheet_patch(expected_rev=service.rev, ops=[op])

            await aim("ECON.annual_profit")
            assert await shown() == ({"objective": None}, 1)
            await aim("ECON.benzene_rate")
            assert await shown() == ({"objective": "mol/s"}, 1)
            await aim("fs.ECON.profit_millions")
            assert await shown() == ({"objective": USD}, 1)

            # One byte, and the same model as far as Pyomo can tell.
            hooks.write_bytes(shipped + b"\n")
            await service.reload_workspace()
            assert await shown() == ({"objective": None}, 0)

    asyncio.run(exercise())


@pytest.mark.unit
def test_label_never_replaces_a_declared_unit():
    def label(units, target="ECON.profit_millions"):
        topology = {"kpi_units": units}
        doc = FlowsheetDocument(optimization=dict(objective=dict(target=target)))
        shipped = {"ECON.profit_millions": USD}
        catalog.label_objective(doc, topology, shipped)
        return topology["kpi_units"]

    assert label({"objective": None}) == {"objective": USD}
    assert label({"objective": "EUR"}) == {"objective": "EUR"}
    assert label({"objective": None}, "cost") == {"objective": None}
    # An objective declared by the user's own model is not Studio's.
    assert label({"mine": None}) == {"mine": None}
    assert label({}) == {}


@pytest.mark.unit
def test_objective_and_limit_units_come_from_pyomo():
    u = pyo.units
    m = pyo.ConcreteModel()
    m.p = pyo.Var(units=u.kPa, initialize=3)
    m.plain = pyo.Var(initialize=1)
    m.zero = pyo.Param(initialize=0, mutable=True)
    m.squared = pyo.Objective(expr=m.p**2)
    m.bare = pyo.Objective(expr=m.plain)
    m.ratio = pyo.Objective(expr=m.p / (2 * u.kPa))
    m.mixed = pyo.Objective(expr=m.p + m.plain)
    m.low = pyo.Constraint(expr=m.p >= 1 * u.kPa)
    m.undefined = pyo.Constraint(expr=m.p ** (1 / m.zero) <= 2)
    m.balance = pyo.Constraint(expr=m.p == 3 * u.kPa)
    view = inspect_model(m, target="all", limit=None).projection
    assert view.topology["kpi_units"] == dict(
        squared="kPa**2", bare=None, ratio=None, mixed=None
    )
    assert {e.name: e.units for e in view.equations} == dict(
        low="kPa", undefined=None, balance=None
    )


@pytest.mark.component
@pytest.mark.solver
@pytest.mark.parametrize("sense", ["minimize", "maximize"])
def test_reported_prices_match_a_centred_difference(studio_project_dir, sense):
    if not pyo.SolverFactory("ipopt").available(exception_flag=False):
        pytest.skip("ipopt unavailable")
    sign = "" if sense == "minimize" else "-"
    (studio_project_dir / "hooks.py").write_text(
        "import pyomo.environ as pyo\n"
        "def post_build(m):\n"
        "    m.fs.p = pyo.Var(units=pyo.units.Pa, initialize=1500)\n"
        "    m.fs.T = pyo.Var(units=pyo.units.K, initialize=350)\n"
        f"    m.fs.cost = pyo.Expression(expr={sign}(\n"
        "        (m.fs.p / pyo.units.Pa / 1000 - 3)**4\n"
        "        + (m.fs.T / pyo.units.K / 100 - 2)**2))\n"
    )
    # The upper limit is typed in kPa on a Pa variable.
    limits = dict(top=("p", "<=", 2, "kPa"), floor=("T", ">=", 300, "K"))

    def limit(name, value):
        target, op, _, units = limits[name]
        return dict(name=name, target=target, sense=op, value=value, units=units)

    save_flowsheet_atomic(
        studio_project_dir,
        FlowsheetDocument(
            mode="optimize",
            optimization=dict(
                objective=dict(target="cost", sense=sense),
                decisions=["p", "T"],
                inequalities=[limit(name, limits[name][2]) for name in limits],
            ),
            solver=dict(name="ipopt", options=dict(tol=1e-10)),
        ),
    )
    session = KernelSession(studio_project_dir)

    def solve():
        reply = call(session, "solve", wait=True)
        assert reply.ok and reply.result["status"] == "converged", reply
        view = session.projection
        return view.topology["kpis"]["objective"], {
            e.name.removeprefix("fs."): e for e in view.equations
        }

    try:
        _, rows = solve()
        assert (rows["top"].ub, rows["top"].units) == (pytest.approx(2000), "Pa")
        assert (rows["floor"].lb, rows["floor"].units) == (300, "K")
        # Stated by hand: tightening either active limit makes the result worse.
        worse = -1 if sense == "minimize" else 1
        assert rows["top"].dual * worse > 0 > rows["floor"].dual * worse
        for name, step, per_unit in (("top", 0.01, 1000), ("floor", 1, 1)):
            value = limits[name][2]
            ends = []
            for end in (value + step, value - step):
                remove = dict(op="remove_inequality", name=name)
                add = dict(op="add_inequality", **limit(name, end))
                assert patch(session, remove, add).ok
                ends.append(solve()[0])
            remove = dict(op="remove_inequality", name=name)
            add = dict(op="add_inequality", **limit(name, value))
            assert patch(session, remove, add).ok
            slope = (ends[0] - ends[1]) / (2 * step * per_unit)
            assert rows[name].dual == pytest.approx(slope, rel=1e-3)
    finally:
        session.close()
