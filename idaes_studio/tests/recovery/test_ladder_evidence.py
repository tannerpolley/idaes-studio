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
"""Job-level rollback, failure evidence, interruption and option isolation."""

import json
import re
import shutil
import subprocess
import sys
from hashlib import sha256
from types import SimpleNamespace

import pyomo.environ as pyo
import pytest
from pyomo.contrib.pynumero.asl import AmplInterface

from idaes_studio.adapters.pipeline import run_solve_pipeline
from idaes_studio.kernel.checkpoint import restore_checkpoint
from idaes_studio.kernel.solver_runtime import SolverRuntime
from idaes_studio.recovery.solve import solve_stage
from idaes_studio.recovery.verify import verify
from idaes_studio.tests.recovery.test_benchmarks import cold_hda, report, solve, values


@pytest.mark.integration
def test_failed_iterate_twice(tmp_path):
    session = cold_hda(tmp_path)
    before = values(session.model)
    hashes = {}
    snapshots = set()
    for _ in range(2):
        run = solve(
            session, "guided", {"stages": ["solve"], "use_hooks": False}, max_iter=3
        )
        result = report(session)
        assert result.status == run["status"] == "failed" and run["iterate_recovered"]
        assert result.stages[1].solve.iterate_recovered
        assert values(session.model) == before
        index = result.evidence
        assert index.failed_snapshot and index.pre_snapshot
        snapshots.update([index.failed_snapshot, index.pre_snapshot])
        job = session.runtime.job_dir
        assert json.loads((job / index.diagnostics).read_text())
        clone = session.model.clone()
        restore_checkpoint(clone, job / index.failed_iterate)
        failed = values(clone)
        assert failed != before
        session.snapshots.restore(clone, index.failed_snapshot)
        assert values(clone) == failed
        paths = [p for p in job.rglob("*") if p.is_file()]
        paths.extend(session.snapshots._path(name) for name in snapshots)
        for path in paths:
            digest = sha256(path.read_bytes()).digest()
            assert hashes.setdefault(path, digest) == digest
        assert not re.search(r"fs\.|\w_\w", result.message)
        trace = [
            json.loads(line) for line in (job / index.trace).read_text().splitlines()
        ]
        assert len(trace) == 2 * len(result.stages)
    assert len(snapshots) == 4


@pytest.mark.integration
def test_cancel_during_homotopy(tmp_path):
    m = pyo.ConcreteModel()
    m.x = pyo.Var(initialize=2)
    m.spec = pyo.Var(initialize=11)
    m.spec.fix()
    m.eq = pyo.Constraint(expr=m.x**2 == m.spec)
    rt = SolverRuntime(tmp_path)

    def progress(event):
        if event.stage == "primary" and "recovery:homotopy" in rt.stages:
            assert m.spec.value == 4
            assert rt.cancel_active_job()

    rt.on_progress = progress
    opts = {
        "studio_recovery": dict(
            stages=["solve", "homotopy"],
            max_iter=1,
            homotopy=dict(variables=["spec"], targets=[11], anchors=[4]),
        )
    }
    result = run_solve_pipeline(m, rt, pipeline="guided", options=opts)
    assert result.status == "cancelled"
    assert m.x.value == 2 and m.spec.value == 11
    assert (
        json.loads((rt.job_dir / "recovery/report.json").read_text())["status"]
        == "cancelled"
    )


@pytest.mark.component
def test_precheck_exception_and_diagnostics_error(tmp_path, monkeypatch):
    def diagnostic_error(*args, **kwargs):
        raise ValueError("diagnostics unavailable")

    monkeypatch.setattr(
        "idaes_studio.recovery.evidence.run_diagnostics", diagnostic_error
    )
    m = pyo.ConcreteModel()
    m.x = pyo.Var([1, 2], initialize=1)
    m.eq = pyo.Constraint(expr=m.x[1] == m.x[2])
    rt = SolverRuntime(tmp_path)
    result = run_solve_pipeline(m, rt, pipeline="guided")
    assert "degrees of freedom" in result.error.message
    root = rt.job_dir / "recovery"
    data = json.loads((root / "report.json").read_text())
    assert data["status"] == "failed" and data["stages"][0]["status"] == "failed"
    assert "diagnostics unavailable" in (root / "diagnostics-failed.json").read_text()


# w**2 == -1 has no solution, so any correct rule refuses this model. IPOPT still
# drives F to exactly 0, where F**1.5 has no usable derivative. AMPL's library
# can end the process there, so the job runs in a child.
REFUSAL_AT_ZERO = """
import json, sys
import pyomo.environ as pyo
from idaes_studio.adapters.pipeline import run_solve_pipeline
from idaes_studio.kernel.checkpoint import restore_checkpoint
from idaes_studio.kernel.solver_runtime import SolverRuntime

m = pyo.ConcreteModel()
m.F = pyo.Var(initialize=1e-3, bounds=(0, None))
m.D = pyo.Var(initialize=1)
m.w = pyo.Var(initialize=1)
m.dry = pyo.Constraint(expr=m.F == 0)
m.drag = pyo.Constraint(expr=m.D == 100 * m.F**1.5)
m.impossible = pyo.Constraint(expr=m.w**2 == -1)
rt = SolverRuntime(sys.argv[1])
run_solve_pipeline(m, rt, pipeline="guided")
after = [m.F.value, m.D.value, m.w.value]
root = rt.job_dir / "recovery"
restore_checkpoint(m, root / "failed-iterate.json.gz")
print(json.dumps([str(root), after, m.F.value]))
"""


@pytest.mark.component
@pytest.mark.skipif(not AmplInterface.available(), reason="PyNumero ASL required")
def test_refusal_at_an_undefined_derivative_reports_and_restores(tmp_path):
    if not shutil.which("ipopt"):
        pytest.skip("Requires IPOPT")
    run = subprocess.run(
        [sys.executable, "-c", REFUSAL_AT_ZERO, str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert run.returncode == 0, run.stderr
    root, after, refused_flow = json.loads(run.stdout.splitlines()[-1])
    assert refused_flow == 0 and after == [1e-3, 1, 1]
    data = json.loads((tmp_path / root / "report.json").read_text())
    assert data["status"] in ("failed", "infeasible")
    diagnostics = json.loads((tmp_path / root / "diagnostics-failed.json").read_text())
    warnings = {w["code"]: w for w in diagnostics["warnings"]}
    assert warnings["undefined_derivatives"]["components"] == ["drag"]
    assert "impossible" in [
        r["name"] for r in diagnostics["scaling"]["large_residuals"]
    ]


@pytest.mark.integration
def test_options_are_private_and_hook_falls_back(tmp_path):
    m = pyo.ConcreteModel()
    m.x = pyo.Var(initialize=3)
    m.eq = pyo.Constraint(expr=m.x**2 == 4)
    rt = SolverRuntime(tmp_path)
    opts = {"studio_recovery": {"stages": ["unit_initialize", "solve"]}}

    def broken(m):
        m.x.fix(1)
        raise ValueError("hook failed")

    run = run_solve_pipeline(
        m,
        rt,
        pipeline="guided",
        options=opts,
        hooks=SimpleNamespace(custom_init=broken),
    )
    assert run.status == "converged" and not m.x.fixed
    data = json.loads((rt.job_dir / "recovery/report.json").read_text())
    assert data["stages"][1]["units"][0]["status"] == "failed"
    assert (
        run_solve_pipeline(m, rt, pipeline="direct", options=opts).status == "converged"
    )
    assert "studio_recovery" in opts


@pytest.mark.unit
def test_failed_polish_preserves_primary_solution():
    m = pyo.ConcreteModel()
    m.x = pyo.Var(initialize=0)
    m.eq = pyo.Constraint(expr=m.x == 2)
    calls = []

    def primary(model, *, options, **kwargs):
        calls.append(options["tol"])
        polish = len(calls) == 2
        assert model.x.value == (2 if polish else 0)
        model.x.set_value(9 if polish else 2)
        rt.iterations = 20 if polish else 4
        rt.restoration_rows = 3 if polish else 0
        rt.iterate_recovered = polish
        rt.termination = "maxIterations" if polish else "optimal"
        rt.last_row = SimpleNamespace(
            inf_pr=7 if polish else 0, inf_du=1 if polish else 0
        )
        return "failed" if polish else "converged"

    rt = SimpleNamespace(primary=primary)
    solve, change = solve_stage(m, rt, options={}, tol=1e-8, max_iter=20, scaled=False)
    assert calls == [1e-8, 1e-10] and m.x.value == 2
    assert (
        solve.status == "converged" and solve.termination == rt.termination == "optimal"
    )
    assert solve.iterations == rt.iterations == 4
    assert solve.final_inf_pr == solve.final_inf_du == 0
    assert not solve.restoration_entered and not solve.iterate_recovered
    checked = verify(m, 1e-8, solve=solve, change=change)
    assert checked.passed and checked.tight_tol_max_rel_change is None
