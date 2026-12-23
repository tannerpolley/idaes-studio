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
import shutil
import threading
import time
from uuid import uuid4

from pyomo.common.fileutils import Executable
from pyomo.contrib.solver.common.results import SolutionStatus, TerminationCondition
from pyomo.contrib.solver.common.util import NoSolutionError
from pyomo.environ import Objective, value

from idaes_studio.adapters.conserved import branch_error
from idaes_studio.adapters.snapshots import SnapshotStore
from idaes_studio.contracts.kernel_msgs import ErrorDetail, JobProgress
from idaes_studio.contracts.mcp_io import SolveRunRecord
from idaes_studio.kernel.checkpoint import capture_checkpoint, restore_checkpoint
from idaes_studio.kernel.ipopt import IterationStream, ManagedIpopt, ensure_ipopt_shim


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
        self.job_id = self._pgid = self.cancel_file = None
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
        if result.solution_status == SolutionStatus.optimal:
            result.solution_loader.load_solution()
            self.branch_error = branch_error(m)
            if self.branch_error is None:
                return "converged"
            self.iterate_recovered = True
            return "failed"
        if condition == TerminationCondition.interrupted:
            return "cancelled"
        if condition == TerminationCondition.maxTimeLimit:
            return "timeout"
        if load_failed_iterate and result.solution_loader is not None:
            try:
                result.solution_loader.load_vars()
            except NoSolutionError:
                pass
            else:
                self.iterate_recovered = True
        if condition in (
            TerminationCondition.provenInfeasible,
            TerminationCondition.locallyInfeasible,
        ):
            return "infeasible"
        return "failed"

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
        operation=None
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
        started = datetime.now(timezone.utc)
        start = time.monotonic()
        self.deadline = start + timeout_s
        self.stages, self.pareto = [], []
        self.branch_error = None
        self.restoration_rows = 0
        self.iterate_recovered = False
        self.iterations = self.last_row = self.termination = None
        self.metadata = dict(
            rev=rev, state_seq=state_seq, struct_hash=struct_hash, actor=actor
        )
        error = before = None
        try:
            try:
                before = capture_checkpoint(m)
                status = (
                    operation(self)
                    if operation
                    else self.primary(
                        m,
                        options=options,
                        require_duals=require_duals or mode == "optimize",
                    )
                )
                if status == "converged" and (
                    message := branch_error(m, targets)
                ):
                    # Initializers and continuation read solver results themselves.
                    status, self.branch_error = "failed", message
                    restore_checkpoint(m, before)
                if status == "failed" and self.branch_error:
                    error = ErrorDetail(code="SOLVE_FAILED", message=self.branch_error)
            except Exception as exc:
                status = "failed"
                error = ErrorDetail(
                    code="SOLVE_FAILED", message=str(exc) or type(exc).__name__
                )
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
                self.job_id = self._pgid = None
                self._accept_cancel = False
