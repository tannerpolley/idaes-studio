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
"""Anchor provenance, step cuts and reaching the actual target."""

import importlib

import pyomo.environ as pyo
import pytest

from idaes_studio.adapters.pipeline import run_solve_pipeline
from idaes_studio.kernel.solver_runtime import SolverRuntime
from idaes_studio.recovery.contracts import RecoveryReport
from idaes_studio.recovery.homotopy import anchor_candidates


@pytest.mark.component
def test_candidate_order(tmp_path):
    from idaes_studio.tests.recovery.test_benchmarks import cstr_model

    m = cstr_model()
    rt = SolverRuntime(tmp_path)
    rt.metadata = {"struct_hash": "same"}
    m.fs.reactor.conversion = pyo.Var(initialize=0.8)
    m.fs.reactor.conversion.fix()
    m.fs.split.split_fraction[0, "purge"].fix(0.05)
    rt.store.save(m, "base", struct_hash="same", solve_summary={"status": "converged"})
    m.fs.reactor.conversion.fix(0.9)
    rt.store.save(
        m, "wrong", struct_hash="other", solve_summary={"status": "converged"}
    )
    candidates = list(anchor_candidates(m, rt))
    assert [c[0] for c in candidates] == [
        "last_converged_snapshot",
        "recycle_split",
        "reaction_extent",
    ]
    snapshot, split, extent = [c[1] for c in candidates]
    assert len(snapshot) == 1 and snapshot[0].anchor == 0.8
    assert len(split) == 1 and "recycle" in split[0].name and split[0].anchor == 0.1
    assert extent[0].anchor == pytest.approx(0.09)


@pytest.mark.integration
def test_cut_and_continue(monkeypatch, tmp_path):
    m = pyo.ConcreteModel()
    m.x = pyo.Var(initialize=2)
    m.spec = pyo.Var(initialize=11)
    m.spec.fix()
    m.eq = pyo.Constraint(expr=m.x**2 == m.spec)
    rt = SolverRuntime(tmp_path)
    direct = run_solve_pipeline(m, rt, pipeline="direct", options={"max_iter": 1})
    assert (
        direct.status == "failed" and direct.termination_condition == "iterationLimit"
    )

    # Reject just the first proposed step, keeping IDAES rollback, step control,
    # subsequent IPOPT solves, polish and verification real.
    module = importlib.import_module("idaes.core.solvers.homotopy")
    original = module.ipopt_solve_with_stats
    steps = []

    def reject_first(model, *args):
        steps.append(model.spec.value)
        if len(steps) == 2:
            return None, False, 1, 0, "-"
        return original(model, *args)

    monkeypatch.setattr(module, "ipopt_solve_with_stats", reject_first)
    plan = dict(
        stages=["solve", "homotopy"],
        max_iter=1,
        homotopy=dict(variables=["spec"], targets=[11], anchors=[4]),
    )
    run = run_solve_pipeline(
        m, rt, pipeline="guided", options={"studio_recovery": plan}
    )
    report = RecoveryReport.model_validate_json(
        (rt.job_dir / "recovery/report.json").read_bytes()
    )
    assert steps[:3] == pytest.approx([4, 4.7, 4.35])
    assert run.status == "converged" and report.continuation_dependent
    assert m.spec.value == 11 and m.x.value == pytest.approx(11**0.5)
