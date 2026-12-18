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
"""Coordinate recovery through Studio's existing service and project storage."""

from datetime import datetime, timezone
import json
from pathlib import Path
from uuid import uuid4

from idaes_studio.contracts import mcp_io as io
from idaes_studio.contracts.ops import PatchRequest, SetBoundsOp, SetSpecOp, UnfixSpecOp
from .advisor import build_advice, checks_for
from .contracts import (
    RecoveryJobSummary,
    RecoveryPlan,
    RecoveryReport,
    RecoveryRunInput,
    RecoveryRunOutput,
    RemediationResult,
    RollbackResult,
)


def _name(name):
    # Same single-segment rule as adapters.snapshots, without loading the kernel.
    if (
        not name
        or name in (".", "..")
        or Path(name).name != name
        or "\\" in name
        or "\x00" in name
    ):
        from idaes_studio.server.supervisor import StudioError

        raise StudioError(
            "VALIDATION_ERROR", "Expected a single job or remediation name"
        )
    return name


class RecoveryFacade:
    def __init__(self, service):
        self.service = service

    def _path(self, relative):
        from idaes_studio.workspace.project import project_path

        try:
            return project_path(self.service.project_dir, f".idaes-studio/{relative}")
        except ValueError as exc:
            from idaes_studio.server.supervisor import StudioError

            raise StudioError("VALIDATION_ERROR", "Unsafe recovery path") from exc

    async def run(self, request, actor="human"):
        if request.timeout_s <= 0:
            from idaes_studio.server.supervisor import StudioError

            raise StudioError("VALIDATION_ERROR", "The timeout must be positive")
        result = await self.service.solve_flowsheet(
            io.SolveFlowsheetInput(
                pipeline="guided",
                options={"studio_recovery": request.plan.model_dump(mode="json")},
                wait=request.wait,
                timeout_s=request.timeout_s,
            ),
            actor=actor,
        )
        return RecoveryRunOutput(
            **result.model_dump(),
            report=await self.report(result.job_id) if request.wait else None,
        )

    async def report(self, job_id):
        path = self._path(f"jobs/{_name(job_id)}/recovery/report.json")
        if path.is_file():
            return RecoveryReport.model_validate_json(path.read_bytes())
        return None

    async def jobs(self, limit=20):
        reports = []
        for path in self._path("jobs").glob("*/recovery/report.json"):
            report = await self.report(path.parents[1].name)
            if report:
                reports.append(
                    RecoveryJobSummary(
                        job_id=report.job_id,
                        status=report.status,
                        started_at=report.started_at,
                        failed_stage=next(
                            (s.id for s in report.stages if s.status == "failed"), None
                        ),
                        pre_snapshot=report.evidence.pre_snapshot,
                        failed_snapshot=report.evidence.failed_snapshot,
                    )
                )
        return sorted(reports, key=lambda r: r.started_at, reverse=True)[
            : max(0, limit)
        ]

    async def advise(self, depth="quick", actor="human"):
        output = await self.service.run_diagnostics(
            io.RunDiagnosticsInput(checks=checks_for(depth)), actor=actor
        )
        projection = await self.service.get_projection()
        jobs = await self.jobs(1)
        latest = await self.report(jobs[0].job_id) if jobs else None
        return build_advice(
            output.report, projection, self.service.document, latest, depth
        )

    def _record(self, key):
        return self._path(f"recovery/remediations/{_name(key)}.json")

    async def _ops(self, p):
        from idaes_studio.server.supervisor import StudioError

        if p.kind == "relax_bound":
            view = await self.service.get_projection()
            v = next(
                (v for v in view.variables if v.name.removeprefix("fs.") == p.target),
                None,
            )
            if v is None or getattr(v, p.side) != p.current:
                raise StudioError(
                    "REV_CONFLICT", "The bound has changed. Run the advisor again."
                )
            return [
                SetBoundsOp(
                    op="set_bounds",
                    target=p.target,
                    lb=p.proposed if p.side == "lb" else v.lb,
                    ub=p.proposed if p.side == "ub" else v.ub,
                    units=p.units,
                )
            ]
        ops = []
        if p.kind == "flip_spec":
            if p.unfix_target:
                ops.append(UnfixSpecOp(op="unfix_spec", target=p.unfix_target))
            if p.fix_target and p.fix_value is not None:
                ops.append(
                    SetSpecOp(
                        op="set_spec",
                        target=p.fix_target,
                        value=p.fix_value,
                        units=p.units,
                    )
                )
            if not ops or (p.fix_target is None) != (p.fix_value is None):
                raise StudioError(
                    "VALIDATION_ERROR",
                    "Provide a specification to release or a quantity and value to fix.",
                )
        return ops

    async def remediate(self, request, actor="human"):
        from idaes_studio.workspace.project import atomic_write_text
        from idaes_studio.server.supervisor import StudioError

        service = self.service
        if service.active_job:
            raise StudioError("JOB_RUNNING", "A Studio job is running")
        if (request.expected_rev, request.expected_state_seq) != (
            service.rev,
            service.state_seq,
        ):
            raise StudioError(
                "REV_CONFLICT", "Advice is out of date; run the advisor again"
            )
        action = request.action
        p = action.params
        if action.kind != p.kind:
            raise StudioError("VALIDATION_ERROR", "Action and parameters must match")
        ops = await self._ops(p)
        key = uuid4().hex[:12]
        checkpoint = f"recovery-pre-{key}"
        path = self._record(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        await service.snapshot_manage(action="save", name=checkpoint, actor=actor)
        if (request.expected_rev, request.expected_state_seq) != (
            service.rev,
            service.state_seq,
        ):
            raise StudioError(
                "REV_CONFLICT", "Advice is out of date; run the advisor again"
            )
        patch = run = None
        stages = []
        if ops:
            patch = await service.apply_flowsheet_patch(
                PatchRequest(expected_rev=request.expected_rev, ops=ops), actor=actor
            )
        else:
            stages.append(
                "unit_initialize" if p.kind == "reinitialize_unit" else "scale"
            )
        if request.then_solve:
            stages.append("solve")
        status = await service.get_status()
        rollback = "undo" if ops else "snapshot"
        record = dict(
            id=key,
            action=action.model_dump(mode="json"),
            checkpoint=checkpoint,
            rollback=rollback,
            undo_depth_after=status["undo_depth"],
            rev_after=service.rev,
            state_seq_after=service.state_seq,
            struct_hash=status["struct_hash"],
            job_id=None,
            created_at=datetime.now(timezone.utc).isoformat(),
            rolled_back=False,
        )
        # Preserve the undo handle even if starting a follow-up solve fails.
        if stages:
            plan = RecoveryPlan(
                stages=stages,
                units=[p.unit_id] if hasattr(p, "unit_id") else [],
                remediation_id=key,
            )
            try:
                run = await self.run(RecoveryRunInput(plan=plan), actor)
                record["job_id"] = run.job_id
            except StudioError as exc:
                if not patch:
                    raise
                record["error"] = exc.error.model_dump(mode="json")
        atomic_write_text(path, json.dumps(record))
        failed = (
            "error" in record
            or (run and run.status not in ("running", "queued", "converged"))
            or (patch and not patch.ok)
        )
        return RemediationResult(
            remediation_id=key,
            kind=p.kind,
            status="failed" if failed else "applied",
            checkpoint=checkpoint,
            rollback=rollback,
            patch=patch,
            run=run,
            message="The action did not finish successfully."
            if failed
            else "Action applied. A restore point is available.",
        )

    async def rollback(self, remediation_id, actor="human"):
        from idaes_studio.workspace.project import atomic_write_text
        from idaes_studio.server.supervisor import StudioError

        path = self._record(remediation_id)
        if not path.is_file():
            raise StudioError("VALIDATION_ERROR", "Unknown remediation")
        record = json.loads(path.read_text())
        status = await self.service.get_status()
        undo = (
            record["rollback"] == "undo"
            and status["undo_depth"] == record["undo_depth_after"]
            and self.service.rev == record["rev_after"]
        )
        result = RollbackResult(
            remediation_id=remediation_id,
            method="undo" if undo else "snapshot",
            status="rejected",
            message="This action has already been rolled back.",
        )
        if record["rolled_back"]:
            return result
        if undo:
            await self.service.undo(actor=actor)
        else:
            try:
                await self.service.snapshot_manage(
                    action="restore", name=record["checkpoint"], actor=actor
                )
            except (ValueError, StudioError) as exc:
                if isinstance(exc, StudioError) and exc.code != "VALIDATION_ERROR":
                    raise
                result.message = "The saved state cannot be restored to this model."
                return result
        record["rolled_back"] = True
        atomic_write_text(path, json.dumps(record))
        result.status = "rolled_back"
        result.message = "The saved state was restored."
        return result
