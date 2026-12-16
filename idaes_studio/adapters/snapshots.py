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
"""Immutable named checkpoints and append-only solver evidence."""

from datetime import datetime, timezone
import gzip
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from idaes.studio.contracts.mcp_io import (
    SnapshotManageOutput,
    SnapshotMeta,
    SolveRunRecord,
)
from idaes.studio.kernel.checkpoint import (
    capture_checkpoint,
    restore_checkpoint,
    variables_in,
)


def _name(name):
    if not name or name in (".", "..") or Path(name).name != name or "\\" in name:
        raise ValueError("Expected a single snapshot or job name")
    return name


def _publish(path, data):
    """Publish complete files without replacing an earlier run or Pareto point."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        try:
            temp.write(data)
            temp.flush()
            os.fsync(temp.fileno())
            os.link(temp.name, path)
        finally:
            os.unlink(temp.name)


class SnapshotStore:
    def __init__(self, project_dir):
        self.root = Path(project_dir) / "snapshots"
        self.runs = self.root / "runs"

    def _path(self, name):
        return self.root / f"{_name(name)}.json.gz"

    def save(
        self,
        m,
        name,
        *,
        rev=0,
        state_seq=0,
        struct_hash="",
        actor="kernel",
        specs=None,
        solve_summary=None,
    ):
        meta = SnapshotMeta(
            name=name,
            timestamp=datetime.now(timezone.utc),
            rev=rev,
            state_seq=state_seq,
            struct_hash=struct_hash,
            actor=actor,
            specs=specs or [],
            solve_summary=solve_summary,
        )
        envelope = meta.model_dump(mode="json")
        envelope["created_at"] = envelope.pop("timestamp")
        envelope["state"] = capture_checkpoint(m)
        data = json.dumps(envelope, allow_nan=False).encode()
        _publish(self._path(name), gzip.compress(data, compresslevel=3))
        return meta

    def _read(self, name):
        with gzip.open(self._path(name), "rt", encoding="utf-8") as file:
            envelope = json.load(file)
        state = envelope.pop("state")
        envelope["timestamp"] = envelope.pop("created_at")
        return SnapshotMeta.model_validate(envelope), state

    def list(self):
        metas = [
            self._read(p.name.removesuffix(".json.gz"))[0]
            for p in self.root.glob("*.json.gz")
        ]
        return sorted(metas, key=lambda meta: meta.timestamp, reverse=True)

    def restore(self, m, name, *, struct_hash=None):
        meta, state = self._read(name)
        if struct_hash is not None and meta.struct_hash != struct_hash:
            raise ValueError("Snapshot belongs to a different model structure")
        restore_checkpoint(m, state)
        return meta

    def diff(self, a, b, top_n=20):
        before, after = (variables_in(self._read(name)[1]) for name in (a, b))
        changes = []
        for name in before.keys() & after.keys():
            x, y = before[name]["value"], after[name]["value"]
            if x is not None and y is not None and x != y:
                changes.append(dict(name=name, before=x, after=y, delta=y - x))
        changes.sort(key=lambda change: (-abs(change["delta"]), change["name"]))
        return changes[:top_n]

    def delete(self, name):
        self._path(name).unlink()

    def manage(self, m, request, **metadata):
        """Dispatch a validated SnapshotManageInput."""
        name = request.name
        if request.action == "list":
            return SnapshotManageOutput(snapshots=self.list())
        if request.action == "save":
            return SnapshotManageOutput(snapshots=[self.save(m, name, **metadata)])
        if request.action == "restore":
            meta = self.restore(m, name, struct_hash=metadata.get("struct_hash"))
            return SnapshotManageOutput(
                snapshots=[meta], loaded=list(variables_in(self._read(name)[1]))
            )
        if request.action == "diff":
            return SnapshotManageOutput(
                diff=self.diff(name, request.compare_to, request.top_n)
            )
        self.delete(name)
        return SnapshotManageOutput()

    def save_run(self, run, metrics=None):
        key = _name(run.job_id) + ".json"
        _publish(self.runs / key, run.model_dump_json().encode())
        # The S0 wire record has no wall_time, inf_pr or inf_du fields.
        if metrics is not None:
            _publish(
                self.runs / "metrics" / key,
                json.dumps(metrics, allow_nan=False).encode(),
            )

    def load_run(self, job_id):
        return SolveRunRecord.model_validate_json(
            (self.runs / f"{_name(job_id)}.json").read_bytes()
        )

    def load_metrics(self, job_id):
        return json.loads(
            (self.runs / "metrics" / f"{_name(job_id)}.json").read_bytes()
        )
