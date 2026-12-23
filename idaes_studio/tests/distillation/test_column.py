"""Structural, independent shortcut and solved-column regressions."""

import json
import asyncio
import math
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pyomo.environ import Constraint, value
from pyomo.util.check_units import assert_units_consistent
from pyomo.contrib.solver.solvers.ipopt import Ipopt
from pyomo.contrib.solver.common.results import SolutionStatus
from idaes.core.util.model_statistics import degrees_of_freedom
from idaes.models_extra.column_models.tray_column import TrayColumn

from idaes_studio.distillation.contracts import (
    ENUM,
    NATIVE,
    Product,
    FugEstimate,
    Purity,
    Recovery,
)
from idaes_studio.distillation.facade import Snapshot, _declaration, DistillationFacade
from idaes_studio.distillation.fug import estimate, split, feed_state
from idaes_studio.distillation.profiles import balances, extract_profile
from idaes_studio.kernel.builder import build_model
from idaes_studio.kernel.checkpoint import capture_checkpoint, variables_in
from idaes_studio.workspace import (
    FlowsheetDocument,
    dump_flowsheet,
    load_flowsheet,
    resolve_ref,
    export_python,
    save_flowsheet_atomic,
)

from .conftest import document


@pytest.mark.unit
def test_workspace_rules():
    doc = document()
    assert load_flowsheet(dump_flowsheet(doc)) == doc
    assert resolve_ref(NATIVE) is TrayColumn
    native = doc.model_copy(deep=True)
    native.units["col"].type_id = NATIVE
    assert _declaration(native, "col")[0].fug_unavailable_reason == (
        "Warm starts require a Studio tray distillation column"
    )
    with pytest.raises(ValueError):
        resolve_ref("distillation:Other")
    spec = document("product").units["col"].config["product_specs"][0]
    for update in [
        dict(number_of_trays=2),
        dict(number_of_trays=10.5),
        dict(feed_tray_location=10),
        dict(condenser_type={"$ref": ENUM + "CondenserType.partialCondenser"}),
        dict(product_specs=[spec]),
        dict(product_specs=[dict(spec, value=1)]),
        dict(product_specs=[spec, spec]),
        dict(product_specs=[dict(spec, component="other")]),
    ]:
        data = doc.model_dump()
        data["units"]["col"]["config"].update(update)
        with pytest.raises(ValueError):
            FlowsheetDocument.model_validate(data)
    data = doc.model_dump()
    data["units"]["col"]["config"]["product_specs"] = [spec]
    data["specs"].append(dict(op="unfix_spec", target="col.condenser.reflux_ratio"))
    assert FlowsheetDocument.model_validate(data)
    data = document("product").model_dump()
    data["specs"][4]["value"] = 0
    with pytest.raises(ValueError, match="nonzero"):
        FlowsheetDocument.model_validate(data)


@pytest.mark.component
@pytest.mark.parametrize(
    "source,dest",
    [
        ("source.outlet", "col.feed"),
        ("fs.source.outlet", "col.feed"),
        ("source.outlet", "fs.col.feed"),
        ("fs.source.outlet", "fs.col.feed_tray.feed"),
        ("source.outlet", "col.feed_tray.feed"),
    ],
)
def test_arcs_and_dof(tmp_path, monkeypatch, inputs, source, dest):
    data = document("connected").model_dump()
    data["arcs"]["a"].update(source=source, destination=dest)
    doc = FlowsheetDocument.model_validate(data)
    model = build_model(doc, tmp_path)
    service = SimpleNamespace(
        document=doc,
        rev=0,
        state_seq=0,
        latest_run=None,
        _write=nullcontext,
        supervisor=SimpleNamespace(
            request=AsyncMock(return_value=variables_in(capture_checkpoint(model)))
        ),
    )
    snap = asyncio.run(DistillationFacade(service)._snapshot("col", inputs))
    assert snap.source == "source"
    if dest == "fs.col.feed_tray.feed":
        result = snap.fug(inputs)
        assert (
            result.distillate.flow_mol_s + result.bottoms.flow_mol_s
            == pytest.approx(40)
        )
    c = model.fs.col
    assert_units_consistent(model)
    assert degrees_of_freedom(model) == 0
    assert (
        sum(
            len(
                list(
                    model.fs.component(k + "_expanded").component_data_objects(
                        Constraint
                    )
                )
            )
            for k in "abc"
        )
        == 15
    )
    assert c.distillate.flow_mol[0] is c.condenser.distillate.flow_mol[0]
    assert c.bottoms.flow_mol[0] is c.reboiler.bottoms.flow_mol[0]

    def check_feed(col, feed, *args):
        assert feed["flow_mol"] == 40 and feed["temperature"] == 368
        raise RuntimeError("Stop after propagation")

    monkeypatch.setattr("idaes_studio.distillation.initialization._seeds", check_feed)
    with pytest.raises(RuntimeError, match="Stop after propagation"):
        c.initialize()
    assert not c.feed.temperature[0].fixed
    c.condenser.reflux_ratio.unfix()
    assert degrees_of_freedom(model) == 1
    c.condenser.reflux_ratio.fix()
    c.feed.temperature[0].fix()
    assert degrees_of_freedom(model) == -1


@pytest.mark.component
def test_zero_reference():
    trace = Product(
        flow_mol_s=1,
        mole_frac={"A": 1e-11, "B": 1 - 1e-11},
        recovery={"A": None, "B": 1 - 1e-11},
    )
    result = balances(
        {"A": 0.0, "B": 1.0}, {"A": 0.08, "B": 0.08}, 0.0, [(trace, 0.0)], [], True
    )
    assert result.relative_component["A"] is None
    assert (
        result.relative_molar < 1e-8
        and result.relative_energy == 0
        and not result.passed
    )


@pytest.mark.solver
@pytest.mark.component
def test_shortcut(tmp_path, inputs):
    c = build_model(document(), tmp_path).fs.col
    est = FugEstimate.model_validate(estimate(c, inputs))
    near = estimate(c, inputs.model_copy(update={"reflux_ratio": est.r_min + 1e-5}))
    x = (near["reflux_ratio"] - est.r_min) / (near["reflux_ratio"] + 1)
    exponent = (1 + 54.4 * x) * (1 - x) / ((11 + 117.2 * x) * math.sqrt(x))
    assert near["n_equilibrium"] == pytest.approx(
        (est.n_min + 1) * math.exp(exponent) - 1, rel=1e-12
    )
    with pytest.raises(ValueError, match="Gilliland.*numerical domain"):
        estimate(
            c,
            inputs.model_copy(
                update={"reflux_ratio": math.nextafter(est.r_min, math.inf)}
            ),
        )
    assert est.q == pytest.approx(0.583114, abs=3e-6)
    assert 1 < est.theta < est.relative_volatility["benzene"]
    assert sum(
        0.5 * a / (a - est.theta) for a in est.relative_volatility.values()
    ) == pytest.approx(1 - est.q)
    assert est.reflux_ratio > est.r_min and est.n_equilibrium > est.n_min
    assert (
        estimate(c, inputs.model_copy(update=dict(reflux_ratio=2)))["n_equilibrium"]
        < est.n_equilibrium
    )
    for i in est.relative_volatility:
        assert sum(
            p.flow_mol_s * p.mole_frac[i] for p in (est.distillate, est.bottoms)
        ) == pytest.approx(20)
    purities = Purity(
        kind="purity",
        distillate_light=est.distillate.mole_frac["benzene"],
        bottoms_heavy=est.bottoms.mole_frac["toluene"],
    )
    assert estimate(c, inputs.model_copy(update=dict(targets=purities)))[
        "n_min"
    ] == pytest.approx(est.n_min)
    for update in [
        dict(light_key="toluene", heavy_key="benzene"),
        dict(reflux_ratio=0.5),
        dict(targets=Purity(kind="purity", distillate_light=0.4, bottoms_heavy=0.95)),
    ]:
        with pytest.raises(ValueError):
            estimate(c, inputs.model_copy(update=update))
    for temp, q in [(350, 1), (380, 0)]:
        c.feed.temperature[0].fix(temp)
        limit = estimate(c, inputs.model_copy(update=dict(reflux_ratio=4)))
        assert limit["q"] == q and 365 < limit["equilibrium_temperature_K"] < 372


@pytest.mark.integration
@pytest.mark.solver
@pytest.mark.parametrize("variant", ["binary", "ternary"])
def test_benchmark(variant, tmp_path, inputs, record_property):
    doc = document(variant)
    m = build_model(doc, tmp_path)
    c = m.fs.col
    assert degrees_of_freedom(m) == 0
    c.initialize()
    solver = Ipopt()
    solver.config.writer_config.linear_presolve = False
    solver.config.solver_options.update(doc.solver["options"])
    assert solver.solve(m).solution_status == SolutionStatus.optimal
    p = extract_profile(c, status="converged")
    d, b = p.summary.distillate, p.summary.bottoms
    target = Recovery(
        kind="recovery",
        light_to_distillate=d.recovery["benzene"],
        heavy_to_bottoms=b.recovery["toluene"],
    )
    est = FugEstimate.model_validate(
        estimate(c, inputs.model_copy(update={"targets": target}))
    )
    evidence = dict(profile=p.model_dump(), shortcut=est.model_dump())
    record_property(variant, json.dumps(evidence))
    print("BENCHMARK", variant, json.dumps(evidence))
    assert p.summary.balances.passed
    check_balances(c, p.summary.balances)
    assert p.summary.condenser_duty_W < 0 < p.summary.reboiler_duty_W
    assert len(p.stages) == 12 and p.stages[5].role == "feed"
    assert [s.idaes_tray_index for s in p.stages] == [None, *range(1, 11), None]
    assert p.stages[0].vapor_flow_mol_s == 0 and set(p.stages[0].k_values.values()) == {
        None
    }
    assert p.stages[1].k_values["benzene"] == pytest.approx(
        p.stages[1].y["benzene"] / p.stages[1].x["benzene"]
    )
    assert est.recommended_trays == 10 and abs(est.n_equilibrium - 11) < 2
    assert [
        p.stages[0].temperature_K,
        p.stages[-1].temperature_K,
        d.flow_mol_s,
        b.flow_mol_s,
    ] == pytest.approx(
        [355.520, 377.317, 19.1000, 20.9000]
        if variant == "binary"
        else [354.083, 374.754, 19.0850, 20.9150],
        abs=0.001,
    )
    if variant == "ternary":
        _, top, btm = split(
            feed_state(c),
            est.relative_volatility,
            "benzene",
            "toluene",
            dict(
                kind="purity",
                distillate_light=est.distillate.mole_frac["benzene"],
                bottoms_heavy=est.bottoms.mole_frac["toluene"],
            ),
        )
        assert top["recovery"]["benzene"] == pytest.approx(target.light_to_distillate)
        assert btm["recovery"]["toluene"] == pytest.approx(target.heavy_to_bottoms)
    values = variables_in(capture_checkpoint(m))
    snap = Snapshot(0, 0, *_declaration(doc, "col"), values, "converged", None)
    assert snap.profile() == p
    values.pop(c.feed.flow_mol[0].name)
    with pytest.raises(ValueError, match="Incomplete"):
        snap.profile()
    c.condenser.heat_duty[0].set_value(-p.summary.condenser_duty_W)
    assert extract_profile(c, status="converged").summary.balances.relative_energy > 0.5


@pytest.mark.integration
@pytest.mark.solver
@pytest.mark.parametrize(
    "variant", ["total", "partial", "side", "product", "product_auto"]
)
def test_options(variant, tmp_path, inputs):
    m = build_model(document(variant), tmp_path)
    c = m.fs.col
    assert degrees_of_freedom(m) == 0
    assert_units_consistent(m)
    c.initialize(fug=estimate(c, inputs) if variant == "product" else None)
    p = extract_profile(c, status="converged")
    assert p.summary.balances.passed
    check_balances(c, p.summary.balances)
    if variant == "side":
        assert p.stages[4].heat_duty_W == 100
        assert p.stages[1].pressure_drop_Pa == pytest.approx(-300)
        assert p.stages[-1].pressure_drop_Pa == pytest.approx(0)
        assert p.summary.distillate.flow_mol_s + p.summary.bottoms.flow_mol_s < 39.6
        c.rectification_section[3].liq_side_sf.fix(0)
        disturbed = extract_profile(c, status="converged").summary.balances
        assert not disturbed.passed
        check_balances(c, disturbed)
    elif variant in ("product", "product_auto"):
        assert p.summary.distillate.mole_frac["benzene"] == pytest.approx(
            0.88, abs=1e-8
        )
        assert p.summary.bottoms.recovery["toluene"] == pytest.approx(0.89, abs=1e-8)
        assert all(not v.fixed for v in c.operating_ratios().values())
        assert all(eq.active for eq in c.product_equations.values())
    else:
        assert p.stages[0].temperature_K == (356 if variant == "partial" else 352)
        if variant == "partial":
            assert p.summary.vapor_product.flow_mol_s > 0
            assert p.stages[0].vapor_flow_mol_s == value(c.vapor_outlet.flow_mol[0])


@pytest.mark.integration
@pytest.mark.solver
def test_standalone(studio_project_dir):
    save_flowsheet_atomic(studio_project_dir, document())
    result = export_python(studio_project_dir, verify=True)
    source = (studio_project_dir / "export_flowsheet.py").read_text()
    assert "idaes_studio" not in source and "idaes.studio" not in source
    assert source.count("class StudioTrayColumnData(") == 1
    print("EXPORT_MAX_RELATIVE", result.max_relative_error)
    assert result.verified and result.max_relative_error < 1e-8
    corrupt = export_python(
        studio_project_dir,
        verify=True,
        reference_values={"col.condenser.heat_duty[0]": 1451422},
    )
    assert not corrupt.verified and corrupt.max_relative_error > 1


@pytest.mark.component
@pytest.mark.solver
def test_seed_transfer_and_cleanup(tmp_path, inputs, monkeypatch):
    c = build_model(document("product"), tmp_path).fs.col
    fug = estimate(c, inputs)
    original = c.feed_tray.initialize
    calls = []

    def observe(**kwargs):
        calls.append((kwargs["state_args_liq"], kwargs["state_args_vap"]))
        return original(**kwargs)

    def interrupt(**kwargs):
        assert not any(eq.active for eq in c.product_equations.values())
        assert c.condenser.reflux_ratio.fixed
        assert value(c.condenser.reflux_ratio) == fug["reflux_ratio"]
        raise RuntimeError("Injected interruption")

    monkeypatch.setattr(c.feed_tray, "initialize", observe)
    monkeypatch.setattr(c.condenser, "initialize", interrupt)
    with pytest.raises(RuntimeError, match="Injected interruption"):
        c.initialize(fug=fug)
    liquid, v = calls[0]
    assert liquid["temperature"] < v["temperature"]
    assert liquid["flow_mol"] == pytest.approx(
        fug["reflux_ratio"] * fug["distillate"]["flow_mol_s"]
    )
    assert v["flow_mol"] == pytest.approx(
        liquid["flow_mol"] + fug["distillate"]["flow_mol_s"] - (1 - fug["q"]) * 40
    )
    assert liquid["mole_frac_comp"] != v["mole_frac_comp"]
    assert c.feed.temperature[0].fixed and value(c.feed.temperature[0]) == 368
    assert all(eq.active for eq in c.product_equations.values())
    assert not any(r.fixed for r in c.operating_ratios().values())
    assert degrees_of_freedom(c) == 0


def check_balances(c, actual):
    feed = c.feed_tray.properties_in_feed[0]
    cond, reb = c.condenser, c.reboiler
    streams = [
        (cond.distillate, cond.control_volume.properties_out[0], "Liq"),
        (reb.bottoms, reb.control_volume.properties_out[0], "Liq"),
    ]
    if hasattr(cond, "vapor_outlet"):
        streams.append(
            (cond.vapor_outlet, cond.control_volume.properties_out[0], "Vap")
        )
    duties = [value(u.heat_duty[0]) for u in (cond, reb)]
    for tray in [
        *c.rectification_section.values(),
        c.feed_tray,
        *c.stripping_section.values(),
    ]:
        if hasattr(tray, "heat_duty"):
            duties.append(value(tray.heat_duty[0]))
        for name, phase in (("liq_side_draw", "Liq"), ("vap_side_draw", "Vap")):
            if hasattr(tray, name):
                streams.append((getattr(tray, name), tray.properties_out[0], phase))

    incoming = {
        i: value(feed.flow_mol * feed.mole_frac_comp[i])
        for i in feed.params.component_list
    }
    mw = {i: value(feed.params.get_component(i).mw) for i in incoming}
    residual = {
        i: flow
        - math.fsum(
            value(port.flow_mol[0] * port.mole_frac_comp[0, i])
            for port, _, _ in streams
            if value(port.flow_mol[0])
        )
        for i, flow in incoming.items()
    }
    mol = math.fsum(residual.values())
    mass = math.fsum(mw[i] * residual[i] for i in incoming)
    hin = math.fsum(
        value(feed.flow_mol_phase[p] * feed.enth_mol_phase[p])
        for p in feed.params.phase_list
    )
    hout = [
        value(port.flow_mol[0] * state.enth_mol_phase[phase])
        for port, state, phase in streams
    ]
    energy = hin + math.fsum(duties) - math.fsum(hout)
    assert actual.component_residual_mol_s == residual
    assert actual.molar_residual_mol_s == mol
    assert actual.mass_residual_kg_s == mass
    assert actual.energy_residual_W == energy
    assert actual.relative_component == {
        i: abs(residual[i]) / incoming[i] for i in incoming
    }
    assert actual.relative_molar == abs(mol) / math.fsum(incoming.values())
    assert actual.relative_mass == abs(mass) / math.fsum(
        mw[i] * incoming[i] for i in incoming
    )
    assert actual.relative_energy == abs(energy) / max(
        abs(hin), math.fsum(map(abs, hout)), math.fsum(map(abs, duties))
    )


@pytest.mark.component
@pytest.mark.parametrize("variant", ["partial", "side"])
def test_dry_product(tmp_path, variant):
    c = build_model(document(variant), tmp_path).fs.col
    state = (
        c.condenser.control_volume if variant == "partial" else c.stripping_section[7]
    ).properties_out[0]
    state.flow_mol_phase["Vap"].set_value(0)
    p = extract_profile(c, status="failed")
    assert len(p.stages) == 12 and not p.summary.balances.passed
    assert math.isfinite(p.summary.balances.energy_residual_W)
    if variant == "partial":
        assert p.summary.vapor_product.flow_mol_s == 0
        assert set(p.summary.vapor_product.mole_frac.values()) == {0}


@pytest.mark.component
def test_reference_decision_order(tmp_path, monkeypatch):
    from idaes_studio.distillation.codegen_support import column_reference
    from idaes_studio.distillation.model import StudioTrayColumnData

    data = document().model_dump()
    target = "col.condenser.reflux_ratio"
    data.update(
        mode="optimize",
        optimization=dict(decisions=[target], objective=dict(target=target)),
    )
    data["solver"] = {"bound_relax_factor": 0, "tol": 1, "options": {"tol": 1e-9}}
    doc = FlowsheetDocument.model_validate(data)
    events = []

    def initialize(col):
        assert col.condenser.reflux_ratio.fixed
        events.append("initialize")

    def solve(self, model):
        assert not model.fs.col.condenser.reflux_ratio.fixed
        assert model.objective.expr is model.fs.col.condenser.reflux_ratio
        options = self.config.solver_options.value()
        assert options == {"bound_relax_factor": 0, "tol": 1e-9}
        events.append("solve")
        return SimpleNamespace(solution_status=SolutionStatus.optimal)

    monkeypatch.setattr(StudioTrayColumnData, "initialize", initialize)
    monkeypatch.setattr(Ipopt, "solve", solve)
    column_reference(doc, tmp_path)
    assert events == ["initialize", "solve"]
