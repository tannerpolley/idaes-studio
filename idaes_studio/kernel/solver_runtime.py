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
"""Single-writer job orchestration, rollback, progress and durable run history."""

from contextlib import contextmanager
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import shutil
import threading
import time
from uuid import uuid4

from pyomo.common.fileutils import Executable
from pyomo.contrib.solver.common.results import SolutionStatus, TerminationCondition
from pyomo.environ import Objective, Var, value

from idaes_studio.adapters.conserved import branch_error
from idaes_studio.adapters.snapshots import SnapshotStore
from idaes_studio.contracts.kernel_msgs import ErrorDetail, JobProgress
from idaes_studio.contracts.mcp_io import SolveRunRecord
from idaes_studio.databank.epcsaft_store import (
    evaluation_error,
    solve_error,
    uses_engine,
)
from idaes_studio.kernel.checkpoint import capture_checkpoint, restore_checkpoint
from idaes_studio.kernel.ipopt import (
    IterationStream,
    ManagedIpopt,
    ensure_ipopt_shim,
    parse_iteration,
)
from idaes_studio.kernel.specs import scaling_refusal

# The last message of a log that ends on it.
_EVALUATION_STOP = re.compile(r"Error evaluating[^\n]*(?:\n\t[^\n]*)*\s*\Z")
_EQUILIBRIUM_BOUNDARY = re.compile(
    r"epcsaft_equilibrium:phase_boundary_not_differentiable:[^:\n]+:"
    r"\s*(?P<detail>[^\n]+?)(?:\s+controls=\[[^\n]*)?$",
    re.MULTILINE,
)
_ABSENT_SOLID = re.compile(
    r"\bsolid\s+(?P<solid>.+?)\s+is absent at the solved state\b"
)
_COMPETING_EVAL_FAILURE = re.compile(
    r"epcsaft_property:|epcsaft_equilibrium:(?!phase_boundary_not_differentiable:)"
    r"|Error evaluating (?:constraint|objective)\s+\d+:|can't evaluate\b"
)


def _equilibrium_boundary_error(log: str) -> str | None:
    """Explain a terminal IPOPT stop caused by an equilibrium phase-boundary refusal.

    Anchored to the current attempt's terminal Invalid-number exit. A recovered
    trial (step cutback or later iteration row), a different EXIT, or a later
    competing evaluation failure returns None.
    """
    last_run = log[log.rfind("This program contains Ipopt") + 1 :]
    match = None
    for match in _EQUILIBRIUM_BOUNDARY.finditer(last_run):
        pass
    if match is None:
        return None
    before_exit, sep, ending = last_run[match.end() :].partition("EXIT:")
    if not sep or "Invalid number" not in ending:
        return None
    if "Cutting back alpha" in before_exit or _COMPETING_EVAL_FAILURE.search(
        before_exit
    ):
        return None
    if any(parse_iteration(line) is not None for line in before_exit.splitlines()):
        return None
    absent = _ABSENT_SOLID.search(match["detail"].strip())
    if absent:
        reason = f"solid {absent['solid']} is absent at the solved state"
        return (
            "The solver stopped because equilibrium derivatives could not be "
            f"evaluated at a phase boundary ({reason}). "
            "Initialize the flowsheet or run Auto."
        )
    return (
        "The solver stopped because equilibrium derivatives could not be "
        "evaluated at a phase boundary. Initialize the flowsheet or run Auto."
    )


class _Interrupted(Exception):
    pass


class SolverRuntime:
    """One active job per kernel. Only cancel_active_job is called concurrently."""

    def __init__(
        self, project_dir, *, on_progress=None, on_iterations=None, executable=None
    ):
        self.studio_dir = Path(project_dir).resolve() / ".idaes-studio"
        self.store = SnapshotStore(project_dir)
        self.executable = (
            executable or shutil.which("ipopt") or Executable("ipopt").path()
        )
        self.on_progress = on_progress
        self.on_iterations = on_iterations
        self._lock = threading.Lock()
        self.job_id = self._pgid = self.cancel_file = self.checkpoint = None
        self._accept_cancel = False

    @property
    def active_pgid(self):
        if self._pgid is not None or not self.job_id:
            return self._pgid
        try:
            return int((self.job_dir / "ipopt.pid").read_text(encoding="ascii"))
        except (FileNotFoundError, ValueError):
            return None

    def cancel_active_job(self, job_id=None):
        with self._lock:
            if not self._accept_cancel or (
                job_id is not None and job_id != self.job_id
            ):
                return False
            # The process owner handles SIGINT and escalation, including the race
            # between requesting cancellation and publishing the solver PID.
            self.cancel_file.touch()
            return True

    def check_cancelled(self):
        if self.cancel_file.exists() or time.monotonic() >= self.deadline:
            raise _Interrupted

    def stage(self, name):
        self.check_cancelled()
        self.stages.append(name)
        if self.on_progress:
            self.on_progress(JobProgress(job_id=self.job_id, stage=name))

    def log_offset(self) -> int:
        try:
            return (self.job_dir / "ipopt.log").stat().st_size
        except FileNotFoundError:
            return 0

    def _iterations(self, rows):
        self.restoration_rows += sum(r.restoration for r in rows)
        self.last_row = rows[-1]
        if self.on_iterations:
            self.on_iterations(rows)
        if self.on_progress:
            self.on_progress(
                JobProgress(job_id=self.job_id, stage=self.stages[-1], iterations=rows)
            )

    def _track(self, pid):
        self._pgid = pid

    @contextmanager
    def legacy_ipopt(self):
        """Scope PATH and Pyomo's cached executable to the single-writer kernel."""
        self.check_cancelled()
        shim = ensure_ipopt_shim(self.studio_dir, self.executable)
        old_path = os.environ["PATH"]
        old_dir = os.environ.get("IDAES_STUDIO_JOB_DIR")
        log = self.job_dir / "ipopt.log"
        stream = IterationStream(self._iterations)
        done = threading.Event()

        def follow():
            with log.open(encoding="utf-8") as file:
                file.seek(offset)
                while True:
                    finished = done.is_set()
                    for line in file:
                        stream.feed(line)
                    if finished:
                        stream.flush()
                        return
                    if time.monotonic() >= self.deadline:
                        self.cancel_file.touch()
                    done.wait(0.02)

        log.touch()
        offset = log.stat().st_size
        watcher = threading.Thread(target=follow)
        os.environ["PATH"] = str(shim.parent) + os.pathsep + old_path
        os.environ["IDAES_STUDIO_JOB_DIR"] = str(self.job_dir)
        Executable("ipopt").rehash()
        watcher.start()
        try:
            yield
        finally:
            done.set()
            watcher.join()
            os.environ["PATH"] = old_path
            if old_dir is None:
                del os.environ["IDAES_STUDIO_JOB_DIR"]
            else:
                os.environ["IDAES_STUDIO_JOB_DIR"] = old_dir
            Executable("ipopt").rehash()

    def primary(
        self, m, *, options=None, require_duals=False, load_failed_iterate: bool = False
    ):
        self.restoration_rows = 0
        self.branch_error, self.iterate_recovered = None, False
        self.stage("primary")
        solver = ManagedIpopt(
            on_iterations=self._iterations,
            cancel_file=self.cancel_file,
            on_pid=self._track,
            require_duals=require_duals,
            executable=self.executable,
        )
        self.last_row = self.termination = self.iterations = None
        self.property_error = self.solver_error = None
        offset = self.log_offset()
        with (self.job_dir / "ipopt.log").open("a", encoding="utf-8") as log:
            result = solver.solve(
                m,
                solver_options=options or {},
                tee=[log],
                time_limit=max(0.001, self.deadline - time.monotonic()),
                raise_exception_on_nonoptimal_result=False,
                load_solutions=False,
            )
        condition = result.termination_condition
        self.termination = condition.name
        self.iterations = result.extra_info.iteration_count
        # Only a loaded solution shows whether the Engine can evaluate it.
        engine = uses_engine(m)
        start = [(v, v.value) for v in m.component_data_objects(Var)] if engine else ()
        if result.solution_status == SolutionStatus.optimal:
            result.solution_loader.load_solution()
            self.property_error = evaluation_error(m)
            if self.property_error is not None:
                self.termination = "propertyEvaluationError"
                self._keep_iterate(load_failed_iterate, start)
                return "failed"
            self.branch_error = branch_error(m)
            if self.branch_error is None:
                return "converged"
            self.iterate_recovered = True
            return "failed"
        if condition == TerminationCondition.interrupted:
            return "cancelled"
        if condition == TerminationCondition.maxTimeLimit:
            return "timeout"
        attempt_log = self.log_text(offset)
        if result.solution_status == SolutionStatus.noSolution:
            # Ipopt can stop on an evaluation error before it writes a solution.
            reason = _EVALUATION_STOP.search(attempt_log)
            if reason:
                self.solver_error = f"Ipopt returned no solution. {reason[0].strip()}"
            elif condition == TerminationCondition.error:
                self.solver_error = _equilibrium_boundary_error(attempt_log)
            if self.solver_error is None:
                detail = getattr(result.extra_info, "solver_message", None)
                if detail:
                    self.solver_error = f"Ipopt returned no solution. {detail}"
        elif load_failed_iterate or engine:
            result.solution_loader.load_vars()
            # The final iterate can show which property limit stopped the solver.
            if engine:
                self.property_error = solve_error(attempt_log, m)
            self._keep_iterate(load_failed_iterate, start)
        if engine and self.property_error is None:
            # A failure at the start leaves no iterate.
            self.property_error = solve_error(attempt_log, m)
        if (
            self.property_error is None
            and self.solver_error is None
            and condition == TerminationCondition.error
        ):
            self.solver_error = _equilibrium_boundary_error(attempt_log)
        if condition in (
            TerminationCondition.provenInfeasible,
            TerminationCondition.locallyInfeasible,
        ):
            return "infeasible"
        return "failed"

    def _keep_iterate(self, keep, start):
        if keep:
            self.iterate_recovered = True
        else:
            for v, x in start:
                v.set_value(x, skip_validation=True)

    def log_text(self, offset=0):
        try:
            with (self.job_dir / "ipopt.log").open("rb") as log:
                log.seek(offset)
                return log.read().decode("utf-8", errors="replace")
        except FileNotFoundError:
            return ""

    def solve(
        self,
        m,
        *,
        job_id=None,
        mode="simulate",
        targets=(),
        options=None,
        timeout_s=600,
        rev=0,
        state_seq=0,
        struct_hash="",
        actor="kernel",
        require_duals=False,
        operation=None,
        property_engines=None,
    ):
        """Run a primary solve or an entire staged operation under one checkpoint.

        targets limits the solid branch check to units that were prepared alone.
        """
        with self._lock:
            if self.job_id is not None:
                raise RuntimeError("A solver job is already running")
            job_id = job_id or uuid4().hex
            if Path(job_id).name != job_id or job_id in (".", "..") or "\\" in job_id:
                raise ValueError("Invalid job ID")
            self.job_dir = self.studio_dir / "jobs" / job_id
            self.job_dir.mkdir(parents=True)
            self.cancel_file = self.job_dir / "cancel"
            self.job_id = job_id
            self._accept_cancel = True
        if refusal := scaling_refusal(m):
            # Refuse within the job, so that it is recorded like any failed run.
            def operation(_):
                raise ValueError(refusal)

        started = datetime.now(timezone.utc)
        start = time.monotonic()
        self.deadline = start + timeout_s
        self.stages, self.pareto = [], []
        self.branch_error = None
        self.restoration_rows = 0
        self.iterate_recovered = False
        self.iterations = self.last_row = self.termination = None
        self.property_error = self.solver_error = None
        self.metadata = dict(
            rev=rev, state_seq=state_seq, struct_hash=struct_hash, actor=actor
        )
        error = before = None
        try:
            try:
                before = self.checkpoint = capture_checkpoint(m)
                status = (
                    operation(self)
                    if operation
                    else self.primary(
                        m,
                        options=options,
                        require_duals=require_duals or mode == "optimize",
                    )
                )
                if status == "converged" and (message := evaluation_error(m)):
                    # Initializers and continuation read solver results themselves.
                    status, self.property_error = "failed", message
                    self.termination = "propertyEvaluationError"
                    restore_checkpoint(m, before)
                if status == "converged" and (
                    message := branch_error(m, targets)
                ):
                    status, self.branch_error = "failed", message
                    restore_checkpoint(m, before)
            except Exception as exc:
                status = "failed"
                # An earlier solve in this run did not end it.
                self.termination = self.branch_error = self.solver_error = None
                error = ErrorDetail(
                    code="SOLVE_FAILED", message=str(exc) or type(exc).__name__
                )
            if status in ("failed", "infeasible"):
                message = self.property_error
                if message is None and property_engines:
                    message = solve_error(
                        self.log_text(), m, error.message if error else ""
                    )
                if message:
                    details = {"solver": error.message} if error else {}
                    error = ErrorDetail(
                        code="SOLVE_FAILED", message=message, details=details
                    )
                elif error is None and self.solver_error:
                    error = ErrorDetail(
                        code="SOLVE_FAILED",
                        message=self.solver_error,
                    )
            # Last, because a trial point in the log can also name a property limit.
            if status == "failed" and self.branch_error:
                error = ErrorDetail(code="SOLVE_FAILED", message=self.branch_error)
            with self._lock:
                if time.monotonic() >= self.deadline:
                    status = "timeout"
                elif self.cancel_file.exists():
                    status = "cancelled"
                self._accept_cancel = False
            if status in ("cancelled", "timeout"):
                self.termination = status
                self.iterate_recovered = False
                error = None
                if before is not None:
                    restore_checkpoint(m, before)
            row = self.last_row
            obj = next(m.component_data_objects(Objective, active=True), None)
            objective = (
                value(obj, exception=False)
                if obj is not None and status == "converged"
                else None
            )
            run = SolveRunRecord(
                job_id=job_id,
                **self.metadata,
                mode=mode,
                status=status,
                started_at=started,
                finished_at=datetime.now(timezone.utc),
                stages=self.stages,
                termination_condition=self.termination,
                objective=(
                    objective if objective is not None else (row.obj if row else None)
                ),
                iterations=row.iter if row else self.iterations,
                max_residual=row.inf_pr if row else None,
                iterate_recovered=self.iterate_recovered,
                pareto=self.pareto,
                error=error,
                property_engines=property_engines or {},
            )
            self.store.save_run(
                run,
                dict(
                    wall_time=time.monotonic() - start,
                    inf_pr=row.inf_pr if row else None,
                    inf_du=row.inf_du if row else None,
                ),
            )
            return run
        finally:
            with self._lock:
                self.job_id = self._pgid = self.checkpoint = None
                self._accept_cancel = False
