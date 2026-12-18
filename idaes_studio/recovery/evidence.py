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
"""Durable, job-scoped recovery reports and restorable intermediate states."""

import json
import time
from contextlib import contextmanager
from datetime import datetime, timezone

from idaes_studio.adapters.diagnostics import run_diagnostics
from idaes_studio.adapters.snapshots import _publish
from idaes_studio.kernel.checkpoint import capture_checkpoint, restore_checkpoint

from .contracts import EvidenceIndex, RecoveryReport, StageRecord


def _now():
    return datetime.now(timezone.utc)


class Evidence:
    def __init__(self, rt, m, plan):
        self.rt, self.m = rt, m
        self.root = rt.job_dir / "recovery"
        self.root.mkdir()
        self.prefix = f"recovery-{rt.job_id[:12]}"
        self.index = EvidenceIndex(
            job_dir=str(rt.job_dir.relative_to(rt.studio_dir.parent)),
            pre_snapshot=f"{self.prefix}-pre",
            ipopt_log="ipopt.log",
            trace="recovery/trace.jsonl",
        )
        self.report = RecoveryReport(
            job_id=rt.job_id,
            plan=plan,
            status="failed",
            rev=rt.metadata["rev"],
            state_seq=rt.metadata["state_seq"],
            struct_hash=rt.metadata["struct_hash"],
            started_at=_now(),
            stages=[],
            evidence=self.index,
            message="Recovery did not finish.",
        )

    def _trace(self, record):
        with (self.rt.job_dir / self.index.trace).open("a", encoding="utf-8") as trace:
            trace.write(record.model_dump_json() + "\n")

    @contextmanager
    def stage(self, name, summary, *, checkpoint=True):
        start = time.monotonic()
        offset = self.rt.log_offset()
        record = StageRecord(
            id=name, status="running", summary=summary, started_at=_now()
        )
        self.report.stages.append(record)
        self._trace(record)
        try:
            self.rt.stage(f"recovery:{name}")
            yield record
            self.rt.check_cancelled()
            if record.status == "running":
                record.status = "ok"
            if checkpoint and record.status != "skipped":
                path = self.root / f"stage-{len(self.report.stages)}-{name}.json.gz"
                capture_checkpoint(self.m, path)
                record.checkpoint = str(path.relative_to(self.rt.job_dir))
                self.index.stage_checkpoints.append(record.checkpoint)
        except Exception:
            record.status = "failed"
            record.summary = "This step could not finish."
            raise
        finally:
            record.finished_at = _now()
            record.wall_s = time.monotonic() - start
            record.log_range = (offset, self.rt.log_offset())
            self._trace(record)

    def _failed(self):
        name = f"{self.prefix}-failed"
        self.rt.store.save(self.m, name, **self.rt.metadata)
        self.index.failed_snapshot = name
        capture_checkpoint(self.m, self.root / "failed-iterate.json.gz")
        self.index.failed_iterate = "recovery/failed-iterate.json.gz"
        try:
            diagnostics = run_diagnostics(
                self.m, checks=["structural", "numerical", "scaling"]
            ).model_dump_json()
        except Exception as exc:
            diagnostics = json.dumps({"error": f"{type(exc).__name__}: {exc}"})
        _publish(self.root / "diagnostics-failed.json", diagnostics.encode())
        self.index.diagnostics = "recovery/diagnostics-failed.json"

    @contextmanager
    def job(self):
        pre = capture_checkpoint(self.m)
        try:
            self.rt.store.save(self.m, self.index.pre_snapshot, **self.rt.metadata)
            yield self.report
        finally:
            try:
                if time.monotonic() >= self.rt.deadline:
                    self.report.status = "timeout"
                elif self.rt.cancel_file.exists():
                    self.report.status = "cancelled"
                if self.report.status != "converged":
                    self.report.message = (
                        "Recovery stopped. The original state was restored."
                    )
                    try:
                        if self.report.status in ("failed", "infeasible"):
                            self._failed()
                    finally:
                        restore_checkpoint(self.m, pre)
            finally:
                self.report.finished_at = _now()
                # Atomic no-replace publication, like snapshots and run records.
                _publish(
                    self.root / "report.json", self.report.model_dump_json().encode()
                )
