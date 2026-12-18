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
"""Regression values and physical invariants for the heated liquid tank."""

from contextlib import contextmanager
from copy import deepcopy
import gzip
import json
import os
import subprocess
import sys
from time import monotonic

import pytest

from idaes_studio.contracts.kernel_msgs import KernelRequest
from idaes_studio.dynamics.benchmark import benchmark_document
from idaes_studio.dynamics.contracts import Run, Seed
from idaes_studio.dynamics.core import simulate
from idaes_studio.dynamics.engine import Request, build
from idaes_studio.dynamics.verify import conservation
from idaes_studio.kernel.ipopt import ManagedIpopt
from idaes_studio.kernel.session import KernelSession
from idaes_studio.workspace import (
    FlowsheetDocument,
    generate_python,
    save_flowsheet_atomic,
)

pytestmark = [pytest.mark.solver, pytest.mark.integration]


def call(session, method, **params):
    response = session.handle(
        KernelRequest(type="request", request_id="test", method=method, params=params)
    )
    assert response.ok, response.error
    return response.result


@pytest.fixture(scope="module")
def operating_point(tmp_path_factory):
    root = tmp_path_factory.mktemp("tank")
    with saved_case(root, benchmark_document()) as case:
        yield case


@contextmanager
def saved_case(root, doc):
    save_flowsheet_atomic(root, doc)
    session = KernelSession(root)
    assert call(session, "solve", pipeline="direct")["status"] == "converged"
    call(session, "snapshot_manage", action="save", name="operating")
    snapshot = root / "snapshots/operating.json.gz"
    before = (
        snapshot.read_bytes(),
        call(session, "export_values"),
        session.rev,
        session.state_seq,
    )
    request = dict(
        project_dir=str(root),
        document=session.document.model_dump(mode="json"),
        struct_hash=session.struct_hash,
        rev=session.rev,
        state_seq=session.state_seq,
        snapshot="operating",
        checkpoint=json.loads(gzip.decompress(before[0])),
        values=None,
        run_id="test",
    )
    yield request
    assert before == (
        snapshot.read_bytes(),
        call(session, "export_values"),
        session.rev,
        session.state_seq,
    )


def worker(payload):
    run = subprocess.run(
        [sys.executable, "-m", "idaes_studio.dynamics.worker"],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        timeout=120,
        check=True,
    )
    return [json.loads(line) for line in run.stdout.splitlines()]


def prepare_case(operating_point, **overrides):
    data = deepcopy(operating_point)
    data["document"]["dynamic"].update(overrides)
    request = Request.model_validate(dict(data, action="run"))
    return build(request, lambda _: None)


def run_case(operating_point, **overrides):
    _, m, s, plan, prepared = prepare_case(operating_point, **overrides)
    result = simulate(
        m, s, plan, prepared, ManagedIpopt(), lambda *_: None, monotonic() + 120
    )
    physical_checks(result["checks"])
    return m, result


def physical_checks(checks):
    assert all(
        checks[k + "_ok"]
        for k in ("units", "bounds", "residuals", "energy", "material")
    )
    assert checks["max_relative_residual"] <= 1e-7
    assert checks["max_material_mol_s"] <= 1e-7
    assert checks["max_energy_w"] <= 1e-5


def traces(result):
    return {item["id"]: item["values"] for item in result["series"]}


@pytest.fixture(scope="module")
def backward(operating_point):
    data = operating_point
    responses = worker(dict(data, action="seed"))
    seed = Seed.model_validate(responses[0]["seed"])
    assert seed.dof == 0 and seed.units_ok
    assert [v.value for v in seed.values] == pytest.approx(
        [308.15, 20861.05938, 303.15]
    )
    runs = [
        Run.model_validate(event["run"]) for event in worker(dict(data, action="run"))
    ]
    assert runs[-1].status == "converged", runs[-1].error
    assert runs[-1].seed.snapshot == "operating"
    assert any(r.stage == "initialize" and 0 < len(r.time) < 101 for r in runs)
    assert all(a.time == b.time[: len(a.time)] for a, b in zip(runs, runs[1:]))
    return runs[-1].model_dump()


def test_backward_pid(backward):
    checks = backward["checks"]
    physical_checks(checks)
    assert [checks[k + "_dof"] for k in ("steady", "plant", "controller", "grid")] == [
        0,
        6,
        8,
        0,
    ]
    values = traces(backward)
    assert backward["time"] == list(range(0, 201, 2))
    assert values["input.0"][10:12] == [303.15, 305.15]
    temp, duty, energy = (values[k] for k in ("pid.cv", "pid.mv", "tank.energy.Liq"))
    assert temp[0] == pytest.approx(308.15, abs=0.001)
    assert duty[0] == pytest.approx(20861.05938, abs=0.1)
    assert energy[0] == pytest.approx(834442.3752, abs=0.01)
    assert values["tank.material.Liq.H2O"][0] == pytest.approx(1107.76, abs=0.001)
    assert max(temp) == pytest.approx(308.563354, abs=0.001)
    peak = temp.index(max(temp))
    assert backward["time"][peak] == 34
    assert duty[peak] == pytest.approx(14439.63, abs=0.1)
    metric = backward["metrics"][0]
    assert metric["settling_time"] == 108
    assert (
        metric["peak_deviation"]
        == metric["overshoot"]
        == pytest.approx(0.413354, abs=0.001)
    )
    assert temp[-1] == pytest.approx(308.150215, abs=0.001)
    assert duty[-1] == pytest.approx(12516.592, abs=0.1)
    assert energy[-1] == pytest.approx(834460.33, abs=0.01)


RADAU = dict(method="dae.collocation", scheme="LAGRANGE-RADAU", ncp=3, nfe=50)


def test_refinement(operating_point, backward):
    _, fine = run_case(
        operating_point,
        discretization=dict(method="dae.finite_difference", scheme="BACKWARD", nfe=200),
    )
    _, radau = run_case(operating_point, discretization=RADAU)
    assert len(radau["time"]) == 151
    peaks = [max(traces(r)["pid.cv"]) for r in (backward, fine, radau)]
    assert peaks[0] < peaks[1] < peaks[2]
    assert peaks[1:] == pytest.approx([308.576724, 308.592026], abs=0.001)
    for r, t, final, settling in [
        (fine, 34, 308.150172, 104),
        (radau, 32.620204, 308.150135, 100.620204),
    ]:
        values = traces(r)["pid.cv"]
        assert r["time"][values.index(max(values))] == t
        assert values[-1] == pytest.approx(final, abs=0.001)
        assert r["metrics"][0]["settling_time"] == pytest.approx(settling)
    assert traces(radau)["pid.mv"][-1] == pytest.approx(12516.608, abs=0.1)


def test_pi_ramp(operating_point):
    plan = benchmark_document().dynamic.model_dump()
    c = plan["controllers"][0]
    c.update(controller_type="PI", gain_d=None)
    plan["disturbances"][0].update(type="ramp", end=40)
    _, r = run_case(operating_point, **dict(plan, discretization=RADAU))
    values = traces(r)
    temp = values["pid.cv"]
    assert r["checks"]["controller_dof"] == 7
    assert r["time"][temp.index(max(temp))] == 44.620204
    assert max(temp) == pytest.approx(308.556242, abs=0.001)
    assert temp[-1] == pytest.approx(308.150304, abs=0.001)
    assert values["pid.mv"][-1] == pytest.approx(12516.636, abs=0.1)
    assert r["metrics"][0]["settling_time"] == pytest.approx(114.579796)


def test_saturation(operating_point):
    events = benchmark_document().dynamic.model_dump()["disturbances"]
    events[0]["change"]["value"] = 8
    _, r = run_case(operating_point, disturbances=events)
    assert traces(r)["pid.cv"][-1] == pytest.approx(311.149574, abs=0.001)
    assert abs(traces(r)["pid.mv"][-1]) < 2e-10
    assert r["metrics"][0]["settling_time"] is None


def test_p_offset_and_gain_conversion(operating_point):
    c = benchmark_document().dynamic.model_dump()["controllers"][0]
    c.update(
        controller_type="P",
        gain_i=None,
        gain_d=None,
        gain_b=None,
        antiwindup="NONE",
        gain_p={"value": 10, "units": "kW/K"},
    )
    _, r = run_case(operating_point, controllers=[c])
    assert r["checks"]["controller_dof"] == 6
    assert traces(r)["pid.cv"][-1] == pytest.approx(308.738788, abs=0.001)
    assert r["metrics"][0]["settling_time"] is None


def test_hold_and_perturbation(operating_point):
    m, r = run_case(operating_point, disturbances=[])
    assert traces(r)["pid.cv"] == pytest.approx([308.15] * 101, abs=0.001)
    assert traces(r)["pid.mv"] == pytest.approx([20861.05938] * 101, abs=0.1)
    assert r["metrics"][0]["settling_time"] == 0
    cv = m.fs.tank.control_volume
    cv.material_holdup[40, "Liq", "NaOH"].set_value(3)
    cv.heat[40].set_value(0)
    checks, failures = conservation(m.fs, benchmark_document().dynamic.model_dump())
    assert not checks["material_ok"] and not checks["energy_ok"]
    assert checks["max_material_mol_s"] == pytest.approx(0.5)
    assert any("NaOH element ending 40" in f for f in failures)


def test_material_step(operating_point):
    event = dict(
        type="step",
        target=dict(unit="tank", variable="inlet.conc_mol_comp", component="NaOH"),
        start=20,
        change=dict(value=50, units="mol/m**3"),
    )
    m, r = run_case(operating_point, controllers=[], disturbances=[event])
    expected = 150 - 50 / (1.1**10)
    assert m.fs.tank.outlet.conc_mol_comp[40, "NaOH"].value == pytest.approx(
        expected, abs=1e-5
    )
    assert traces(r)["tank.material.Liq.NaOH"][20] == pytest.approx(
        0.02 * expected, abs=0.001
    )


def test_standalone_export(tmp_path, backward):
    path = tmp_path / "tank.py"
    source = generate_python(benchmark_document())
    assert "idaes_studio" not in source
    path.write_text(source)
    # -I still allows an editable install's meta path finder. Block Studio
    # imports explicitly and prove it is inaccessible before executing.
    script = """
import json, runpy, sys
sys.modules["idaes_studio"] = None
try:
    import idaes_studio
except ModuleNotFoundError:
    pass
else:
    raise AssertionError("Studio importable")
scope = runpy.run_path("tank.py",run_name="__main__")
assert not scope["m"].fs.config.dynamic and scope["dynamic_model"].fs.config.dynamic
print(json.dumps(scope["trajectory"], allow_nan=False))
"""
    run = subprocess.run(
        [sys.executable, "-I", "-c", script],
        cwd=tmp_path,
        text=True,
        capture_output=True,
        env=dict(os.environ, PYTHONPATH=""),
        timeout=120,
    )
    assert run.returncode == 0, run.stderr
    actual = json.loads(run.stdout.splitlines()[-1])
    assert actual["time"] == backward["time"]
    assert len(actual["series"]) == len(backward["series"])
    for trace, expected in zip(actual["series"], deepcopy(backward["series"])):
        assert trace.pop("values") == pytest.approx(expected.pop("values"), abs=1e-7)
        assert trace == expected
    assert actual["checks"] == pytest.approx(backward["checks"], abs=1e-8)
    assert actual["metrics"][0] == pytest.approx(backward["metrics"][0], abs=1e-8)


def test_failed_worker_preserves_snapshot(operating_point):
    req = deepcopy(operating_point)
    req["checkpoint"]["specs"].reverse()
    result = worker(dict(req, action="run"))[-1]["run"]
    assert result["status"] == "failed" and result["stage"] == "seed"
    assert "specifications" in result["error"]["message"]
    assert result["checks"] is None and not result["time"]


def test_small_step(operating_point):
    step = deepcopy(operating_point["document"]["dynamic"]["disturbances"][0])
    step["change"]["value"] = 0.001
    _, result = run_case(operating_point, disturbances=[step])
    metric = result["metrics"][0]
    assert 0 < metric["peak_deviation"] < 0.0005
    assert metric["settling_time"] == 0


def test_algebraic_heater_boundary(tmp_path):
    doc = benchmark_document().model_dump()
    doc["units"]["heater"] = deepcopy(doc["units"]["tank"])
    doc["arcs"]["link"] = dict(source="tank.outlet", destination="heater.inlet")
    doc["specs"].append(dict(target="heater.heat_duty[0]", value=1000))
    doc["dynamic"]["discretization"]["nfe"] = 10
    with saved_case(tmp_path, FlowsheetDocument.model_validate(doc)) as case:
        m, _ = run_case(case)
        heater = m.fs.heater
        assert not heater.config.dynamic
        heater.heat_duty[40].set_value(2000)
        naoh = heater.outlet.conc_mol_comp[40, "NaOH"]
        naoh.set_value(naoh.value + 100)
        checks, failures = conservation(m.fs, doc["dynamic"])
        assert not checks["energy_ok"] and not checks["material_ok"], failures
        assert checks["max_energy_w"] == pytest.approx(1000)
        assert checks["max_material_mol_s"] == pytest.approx(0.1)

        # Balance the heater locally while leaving the internal arc inconsistent.
        heater.heat_duty[40].set_value(1000)
        heater.inlet.conc_mol_comp[40, "NaOH"].set_value(naoh.value)
        checks, failures = conservation(m.fs, doc["dynamic"])
        assert checks["energy_ok"] and not checks["material_ok"]
        assert any("external NaOH" in error for error in failures)


def test_failed_iterate(tmp_path):
    doc = benchmark_document().model_dump()
    doc["specs"].append(
        dict(op="set_bounds", target="tank.outlet.temperature[0]", lb=None, ub=308.16)
    )
    with saved_case(tmp_path, FlowsheetDocument.model_validate(doc)) as case:
        result = worker(dict(case, action="run"))[-1]["run"]
        assert result["status"] == "failed" and result["stage"] == "initialize", result[
            "error"
        ]
        assert result["time"][-1] == 20
        assert all(len(t["values"]) == len(result["time"]) for t in result["series"])
        iterate = result["error"]["details"]["failed_iterate"]
        assert iterate["time"] == [22] and iterate["element"] == 11
        json.dumps(iterate, allow_nan=False)
        for key in ("properties_out", "properties_in", "energy_holdup", "heat["):
            assert any(key in name for name in iterate["values"])
