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
"""Numerical rollback, migration and append-only evidence."""

import gzip
import json

import pyomo.environ as pyo
import pytest

pytest.importorskip("fastapi")
from idaes_studio.adapters.snapshots import SnapshotStore
from idaes_studio.contracts.mcp_io import SnapshotManageInput
from idaes_studio.kernel.checkpoint import (
    apply_partial_warm_start,
    capture_checkpoint,
    restore_checkpoint,
)
from idaes_studio.kernel.solver_runtime import SolverRuntime


@pytest.mark.unit
def test_indexed_migration():
    old = pyo.ConcreteModel()
    old.x = pyo.Var([1, 3, 4, 5, 6], initialize={1: 1, 3: 3, 4: 4, 5: 5.5, 6: 6})
    old.removed = pyo.Var(initialize=2)
    old.temp = pyo.Var(initialize=1, units=pyo.units.K)
    new = pyo.ConcreteModel()
    new.x = pyo.Var(range(1, 7), initialize=0)
    new.x[4].setub(3)
    new.x[5].domain = pyo.Integers
    new.x[6].fix(0)
    new.temp = pyo.Var(initialize=2, units=pyo.units.m)
    report = apply_partial_warm_start(new, capture_checkpoint(old))
    assert report == {
        "loaded": 2,
        "missing": ["x[2]"],
        "skipped": ["x[4]", "x[5]", "x[6]", "temp"],
    }
    assert new.x.extract_values() == {1: 1, 2: 0, 3: 3, 4: 0, 5: 0, 6: 0}
    assert new.temp.value == 2


@pytest.mark.unit
def test_gzip_and_suffix_rollback(tmp_path):
    m = pyo.ConcreteModel()
    m.x = pyo.Var(initialize=0.123456789012345)
    m.y = pyo.Var()
    m.dual = pyo.Suffix(direction=pyo.Suffix.IMPORT)
    m.c = pyo.Constraint(expr=m.x**2 == 1)
    path = tmp_path / "checkpoint.json.gz"
    capture_checkpoint(m, path)
    m.x.fix(4)
    m.x.setub(5)
    m.y.set_value(2)
    m.c.deactivate()
    m.dual[m.c] = 2
    restore_checkpoint(m, path)
    assert m.x.value == 0.123456789012345 and m.x.ub is None and not m.x.fixed
    assert m.y.value is None and m.c.active and not m.dual


@pytest.mark.unit
def test_snapshot_manage(tmp_path):
    m = pyo.ConcreteModel()
    m.x = pyo.Var([1, 2, 3], initialize=1)
    store = SnapshotStore(tmp_path)

    def manage(action, name=None, **args):
        return store.manage(
            m,
            SnapshotManageInput(action=action, name=name, **args),
            rev=5,
            state_seq=9,
            struct_hash="abc",
            actor="test",
            specs=[{"x": 1}],
        )

    a = manage("save", "a").snapshots[0]
    with gzip.open(tmp_path / "snapshots/a.json.gz") as f:
        envelope = json.load(f)
    assert envelope["created_at"] and envelope["specs"] == [{"x": 1}]
    m.x[1].set_value(4)
    m.x[2].set_value(-9)
    b = manage("save", "b").snapshots[0]
    assert manage("list").snapshots == [b, a]
    assert manage("diff", "a", compare_to="b", top_n=1).diff == [
        dict(name="x[2]", before=1, after=-9, delta=-10)
    ]
    with pytest.raises(FileExistsError):
        manage("save", "a")
    with pytest.raises(ValueError):
        store.restore(m, "a", struct_hash="wrong")
    assert m.x[2].value == -9
    assert manage("restore", "a").loaded == ["x[1]", "x[2]", "x[3]"]
    assert m.x.extract_values() == {1: 1, 2: 1, 3: 1}
    manage("delete", "a")
    assert manage("list").snapshots == [b]
    with pytest.raises(ValueError):
        manage("delete", "../b")


@pytest.mark.unit
def test_durable_failure(tmp_path):
    def fail(rt):
        rt.stage("precheck")
        raise ValueError("bad specification")

    runtime = SolverRuntime(tmp_path)
    record = runtime.solve(pyo.ConcreteModel(), operation=fail)
    assert record.status == "failed" and record.error.message == "bad specification"
    store = SnapshotStore(tmp_path)
    with pytest.raises(FileExistsError):
        store.save_run(record.model_copy(update={"status": "converged"}))
    assert store.load_run(record.job_id) == record
    assert store.load_metrics(record.job_id)["wall_time"] > 0
