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
"""Plan, seed and target rejection must happen before initialization."""

from copy import deepcopy

import pytest
import pyomo.environ as pyo
from pydantic import ValidationError

from idaes_studio.dynamics.benchmark import benchmark_document, template_yaml
from idaes_studio.dynamics.contracts import DynamicSpec, Trial
from idaes_studio.dynamics.core import bind
from idaes_studio.dynamics.engine import build, Request
from idaes_studio.kernel.builder import build_model
from idaes_studio.kernel.checkpoint import capture_checkpoint, variables_in
from idaes_studio.workspace import (
    FlowsheetDocument,
    code_fingerprint,
    compute_struct_hash,
    generate_python,
    load_flowsheet,
)


@pytest.mark.unit
def test_portable_template_and_steady_compatibility():
    doc = benchmark_document()
    assert load_flowsheet(template_yaml()) == doc
    steady = doc.model_copy(update={"dynamic": None})
    assert "dynamic" not in steady.model_dump()
    assert compute_struct_hash(doc) == compute_struct_hash(steady)
    assert "dynamic_model" not in generate_python(steady)
    assert Trial(rev=0, state_seq=1, snapshot=None).model_dump() == {
        "rev": 0,
        "state_seq": 1,
    }
    doc.dynamic.controllers[0].id = "tank"
    with pytest.raises(ValidationError, match="unique"):
        generate_python(doc)


@pytest.mark.unit
@pytest.mark.parametrize(
    "path",
    [
        "inlet.temperature[0]",
        "inlet.__class__",
        "inlet..temperature",
        "inlet.temperature()",
        "_private",
        "class",
    ],
)
def test_paths(path):
    doc = benchmark_document().model_dump()
    doc["dynamic"]["controllers"][0]["cv"]["variable"] = path
    with pytest.raises(ValidationError, match="Invalid component"):
        FlowsheetDocument.model_validate(doc)


@pytest.mark.unit
@pytest.mark.parametrize(
    "fields,error",
    [
        (dict(initial_time=1), "initial_time"),
        (dict(t_end=0), "initial_time"),
        (dict(t_end=float("inf")), "finite"),
        (dict(t_end=1e-7), "collapses"),
        (dict(time_units="days"), "Input should be"),
        (dict(holdups=[]), "at least 1"),
        (
            dict(
                discretization=dict(
                    method="dae.finite_difference", scheme="BACKWARD", nfe=2001
                )
            ),
            "2000",
        ),
        (
            dict(
                discretization=dict(
                    method="dae.collocation", scheme="LAGRANGE-RADAU", nfe=1, ncp=6
                )
            ),
            "less than",
        ),
        (
            dict(
                discretization=dict(
                    method="dae.finite_difference", scheme="BACKWARD", nfe=1.5
                )
            ),
            "integer",
        ),
        (
            dict(
                discretization=dict(
                    method="dae.finite_difference", scheme="BACKWARD", nfe=10, ncp=2
                )
            ),
            "Extra inputs",
        ),
    ],
)
def test_grid(fields, error):
    plan = benchmark_document().dynamic.model_dump()
    with pytest.raises(ValidationError, match=error):
        DynamicSpec.model_validate(dict(plan, **fields))


@pytest.mark.unit
def test_events_and_writers():
    plan = benchmark_document().dynamic.model_dump()
    event = plan["disturbances"][0]
    event["start"] = 20.3
    with pytest.raises(ValidationError, match="nearest usable time 20"):
        DynamicSpec.model_validate(plan)
    event.update(type="ramp", start=20, end=20)
    with pytest.raises(ValidationError, match="start < end"):
        DynamicSpec.model_validate(plan)
    event.update(end=40, target=plan["controllers"][0]["mv"])
    with pytest.raises(ValidationError, match="Duplicate"):
        DynamicSpec.model_validate(plan)
    plan["disturbances"] = []
    plan["controllers"].append(dict(plan["controllers"][0], id="other"))
    with pytest.raises(ValidationError, match="Duplicate"):
        DynamicSpec.model_validate(plan)


@pytest.mark.unit
@pytest.mark.parametrize(
    "changes",
    [
        dict(gain_i=None),
        dict(gain_b=None),
        dict(gain_d=None),
        dict(controller_type="PI"),
        dict(mv_bounds=None),
        dict(antiwindup="NONE"),
        dict(mv_bounds=dict(lower=10, upper=0, units="W")),
    ],
)
def test_tuning(changes):
    plan = benchmark_document().dynamic.model_dump()
    plan["controllers"][0].update(changes)
    with pytest.raises(ValidationError):
        DynamicSpec.model_validate(plan)


@pytest.fixture
def request_data(tmp_path):
    doc = benchmark_document()
    model = build_model(doc, tmp_path)
    # Construct the analytic steady state without calling any solver.
    tank = model.fs.tank
    for key, var in tank.inlet.vars.items():
        for index, v in var.items():
            tank.outlet.vars[key][index].set_value(v.value)
    tank.outlet.temperature[0].set_value(308.15)
    state = capture_checkpoint(model)
    data = dict(
        project_dir=str(tmp_path),
        document=doc.model_dump(),
        snapshot=None,
        checkpoint=None,
        values=variables_in(state),
        live=dict(
            dof=0,
            variables={
                v.name: [v.fixed, v.lb, v.ub]
                for v in model.component_data_objects(pyo.Var)
            },
            active=[
                c.name
                for c in model.component_data_objects(pyo.Constraint, active=True)
            ],
        ),
        struct_hash=compute_struct_hash(doc, code_fingerprint(tmp_path)),
        action="seed",
        run_id="test",
        rev=0,
        state_seq=1,
    )
    return data, model


@pytest.mark.component
@pytest.mark.parametrize(
    "case,match",
    [
        ("gain", "convert"),
        ("bounds", "MV bounds"),
        ("volume", "convert"),
        ("phase", "Unsupported inventory"),
        ("stale", "Stale"),
        ("infeasible", "residual"),
        ("missing", "Seed variables"),
        ("fixed", "Incompatible seed"),
        ("flag", "fixed flag.*heat"),
        ("equation", "active equations.*enthalpy_balances"),
    ],
)
def test_incompatible_inputs(request_data, case, match):
    data, model = request_data
    spec = data["document"]["dynamic"]
    controller = spec["controllers"][0]
    if case == "gain":
        controller["gain_d"]["units"] = "W/K"
    elif case == "bounds":
        controller["mv_bounds"]["upper"] = 20000
    elif case == "volume":
        spec["holdups"][0]["volume"]["units"] = "W"
    elif case == "phase":
        spec["holdups"][0]["phase"] = "Vap"
    elif case == "stale":
        data["struct_hash"] = "stale"
    elif case == "infeasible":
        data["values"][model.fs.tank.outlet.temperature[0].name]["value"] = 310
    elif case == "flag":
        data["live"]["variables"][model.fs.tank.heat_duty[0].name][0] = False
    elif case == "equation":
        data["live"]["active"].remove(
            model.fs.tank.control_volume.enthalpy_balances[0].name
        )
    elif case == "fixed":
        data["values"][model.fs.tank.inlet.temperature[0].name]["value"] = 300
    else:
        data["values"].popitem()
    with pytest.raises(ValueError, match=match):
        build(Request.model_validate(data), lambda _: None)


@pytest.mark.component
@pytest.mark.parametrize(
    "variable,component,error",
    [
        ("control_volume.heat", None, "Duplicate"),
        ("inlet.conc_mol_comp", "missing", "Invalid component"),
        ("inlet.conc_mol_comp", None, "Missing"),
        ("outlet.temperature", None, "independent"),
        ("control_volume.material_balances", None, "time-indexed Var"),
        ("missing", None, "Unknown"),
    ],
)
def test_resolved_targets(request_data, variable, component, error):
    data, m = request_data
    plan = deepcopy(data["document"]["dynamic"])
    plan["disturbances"][0]["target"].update(variable=variable, component=component)
    with pytest.raises(ValueError, match=error):
        bind(m.fs, plan)


@pytest.mark.component
def test_infeasible_named_seed(request_data):
    data, m = request_data
    m.fs.tank.outlet.temperature[0].set_value(310)
    data.update(
        snapshot="bad",
        values=None,
        checkpoint=dict(
            name="bad",
            struct_hash=data["struct_hash"],
            specs=data["document"]["specs"],
            state=capture_checkpoint(m),
        ),
    )
    with pytest.raises(ValueError, match="enthalpy_balances.*nominal-relative"):
        build(Request.model_validate(data), lambda _: None)


@pytest.mark.component
def test_time_mapping_and_tuning(request_data):
    data, _ = request_data
    plan = data["document"]["dynamic"]
    plan.update(initial_time=10, t_start=10, t_end=210, time_units="min")
    plan["discretization"]["nfe"] = 20
    plan["disturbances"][0]["start"] = 10
    _, m, _, _, prepared = build(Request.model_validate(data), lambda _: None)
    assert prepared[0]["grid_dof"] == 0
    assert m.fs.tank.inlet.temperature[10].value == 303.15
    assert m.fs.tank.inlet.temperature[20].value == 305.15
    assert m.fs.pid.gain_i[20].value == 30000
    assert m.fs.pid.gain_d[20].value == pytest.approx(5000 / 60)
    assert m.fs.pid.gain_b[20].value == 12
    assert m.fs.tank.heat_duty[10].fixed and not m.fs.tank.heat_duty[20].fixed
