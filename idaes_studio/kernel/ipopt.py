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
"""IPOPT transport shared by Pyomo's contributed solver and legacy ASL calls."""

import os
from pathlib import Path
import re
import selectors
import shlex
import shutil
import signal
import subprocess
import sys
import time

if __name__ != "__main__":
    from pyomo.contrib.solver.solvers import ipopt as pyomo_ipopt
    from pyomo.environ import Suffix

    from idaes.studio.contracts.kernel_msgs import IpoptIterationRow


def _signal_group(pgid, sig):
    try:
        os.killpg(pgid, sig)
    except ProcessLookupError:
        pass


def _run_process(cmd, env, on_line, cancelled, on_pid, timeout=None):
    """Pipe complete lines without blocking cancellation on a silent solver."""
    stdbuf = shutil.which("stdbuf")
    if stdbuf:
        cmd = [stdbuf, "-oL", *cmd]
    start = time.monotonic()
    interrupted = None
    reason = None
    with subprocess.Popen(
        cmd,
        env=env,
        start_new_session=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    ) as process, selectors.DefaultSelector() as selector:
        try:
            on_pid(process.pid)
            selector.register(process.stdout, selectors.EVENT_READ)
            pending = b""
            while selector.get_map() or process.poll() is None:
                now = time.monotonic()
                if interrupted is None:
                    if cancelled():
                        reason = "cancelled"
                    elif timeout is not None and now - start >= timeout:
                        reason = "timeout"
                    if reason:
                        interrupted = now
                        _signal_group(process.pid, signal.SIGINT)
                elif now - interrupted >= 3:
                    _signal_group(process.pid, signal.SIGKILL)
                if not selector.get_map():
                    try:
                        process.wait(timeout=0.03)
                    except subprocess.TimeoutExpired:
                        pass
                elif selector.select(0.03):
                    chunk = os.read(process.stdout.fileno(), 65536)
                    if not chunk:
                        selector.unregister(process.stdout)
                        if pending:
                            on_line(pending.decode(errors="replace"))
                        continue
                    *lines, pending = (pending + chunk).split(b"\n")
                    for line in lines:
                        on_line(line.decode(errors="replace") + "\n")
            return process.returncode, reason
        finally:
            if process.poll() is None or reason:
                _signal_group(process.pid, signal.SIGKILL)
            process.wait()
            on_pid(None)


def _shim_main(directory, *cmd):
    job = Path(os.getenv("IDAES_STUDIO_JOB_DIR", directory))
    pid = job / "ipopt.pid"
    cancel = job / "cancel"
    if cancel.exists():
        return 130

    def track(pgid):
        if pgid is None:
            pid.unlink(missing_ok=True)
        else:
            pid.write_text(str(pgid), encoding="ascii")

    with (job / "ipopt.log").open("a", buffering=1, encoding="utf-8") as log:

        def tee(line):
            log.write(line)
            sys.stdout.write(line)
            sys.stdout.flush()

        code, reason = _run_process(cmd, os.environ, tee, cancel.exists, track)
        return 130 if reason else code


# The generated executable enters here before importing Pyomo. Homotopy
# invokes a fresh shim for every step, including short version probes.
if __name__ == "__main__":
    sys.exit(_shim_main(*sys.argv[1:]))


def ensure_ipopt_shim(studio_dir, real_ipopt_path):
    """Return a PATH-ready executable. PID and PGID are identical per session."""
    directory = Path(studio_dir).resolve()
    shim = directory / "bin" / "ipopt"
    shim.parent.mkdir(parents=True, exist_ok=True)
    real = Path(real_ipopt_path).resolve(strict=True)
    if real == shim.resolve():
        raise ValueError("IPOPT shim cannot invoke itself")
    command = shlex.join(
        [sys.executable, "-S", str(Path(__file__).resolve()), str(directory), str(real)]
    )
    script = f'#!/bin/sh\nexec {command} "$@"\n'
    if not os.access(shim, os.X_OK) or shim.read_text(encoding="utf-8") != script:
        temp = shim.with_suffix(".tmp")
        temp.write_text(script, encoding="utf-8")
        temp.chmod(0o700)
        temp.replace(shim)
    return shim


def parse_iteration(line):
    """Ignore non-rows, including IPOPT's repeated column headings."""
    parts = re.sub(r"^\s*(\d+r?)(?=-)", r"\1 ", line).split()
    if len(parts) < 10 or not parts[0].removesuffix("r").isdigit():
        return None
    try:
        return IpoptIterationRow(
            iter=int(parts[0].removesuffix("r")),
            restoration=parts[0].endswith("r"),
            obj=float(parts[1]),
            inf_pr=float(parts[2]),
            inf_du=float(parts[3]),
            lg_mu=float(parts[4]),
            d_norm=float(parts[5]),
            lg_rg=None if parts[6] == "-" else float(parts[6]),
            alpha_du=float(parts[7]),
            alpha_pr=float(parts[8].rstrip("fFhHkKnNRwSstTr")),
            ls=int(parts[9]),
        )
    except ValueError:
        return None


class IterationStream:
    """Batch without dropping rows, flushing the first and last promptly."""

    def __init__(self, callback):
        self.callback = callback
        self.pending = []
        self.last = None
        self.next_emit = 0

    def feed(self, line):
        row = parse_iteration(line)
        if row is not None:
            self.last = row
            self.pending.append(row)
            if time.monotonic() >= self.next_emit:
                self.flush()

    def flush(self):
        if self.pending:
            rows, self.pending = self.pending, []
            self.next_emit = time.monotonic() + 0.1
            if self.callback:
                self.callback(rows)


class ManagedIpopt(pyomo_ipopt.Ipopt):
    """Pyomo 6.11 Ipopt with interruptible, line-buffered subprocess I/O."""

    def __init__(
        self,
        *,
        on_iterations=None,
        cancel_file=None,
        cancel_event=None,
        on_pid=None,
        require_duals=False,
        **kwargs,
    ):
        super().__init__(**kwargs)
        self.on_iterations = on_iterations
        self.cancel_file = Path(cancel_file) if cancel_file is not None else None
        self.cancel_event = cancel_event
        self.on_pid = on_pid or (lambda pid: None)
        self.require_duals = require_duals
        self.last_row = None

    def _cancelled(self):
        return (self.cancel_file is not None and self.cancel_file.exists()) or (
            self.cancel_event is not None and self.cancel_event.is_set()
        )

    def solve(self, model, *, require_duals=None, **kwds):
        self.last_row = None
        if require_duals is None:
            require_duals = self.require_duals
        if require_duals:
            if not hasattr(model, "dual"):
                model.dual = Suffix(direction=Suffix.IMPORT)
            elif not model.dual.import_enabled():
                model.dual.direction = Suffix.IMPORT_EXPORT
            writer = dict(kwds.get("writer_config", {}))
            writer["linear_presolve"] = False
            kwds["writer_config"] = writer
        return super().solve(model, **kwds)

    def _run_ipopt(self, results, config, nl_info, basename, timer, model):
        # Keep NL generation, option handling, ASL loading and status mapping
        # in Pyomo. Only the subprocess boundary needs a different lifecycle.
        exe = config.executable.path()
        if not exe:
            raise pyomo_ipopt.ApplicationError("ipopt executable not found")
        env = os.environ.copy()
        if nl_info.external_function_libraries:
            env["AMPLFUNC"] = pyomo_ipopt.amplfunc_merge(
                env, *nl_info.external_function_libraries
            )
        options = config.solver_options.value()
        if config.time_limit is not None:
            options["max_cpu_time"] = config.time_limit
        cmd = [
            exe,
            basename + ".nl",
            "-AMPL",
            *self._process_options(basename + ".opt", options),
        ]
        results.solver_version = self._get_version(exe)
        results.extra_info.command_line = cmd
        lines = []
        stream = IterationStream(self.on_iterations)

        def output(line):
            lines.append(line)
            stream.feed(line)
            for target in config.tee:
                target.write(line)
                target.flush()

        timer.start("subprocess")
        try:
            code, reason = _run_process(
                cmd, env, output, self._cancelled, self.on_pid, config.time_limit
            )
        finally:
            timer.stop("subprocess")
            stream.flush()
            self.last_row = stream.last
        results.solver_log = "".join(lines)
        results.extra_info.return_code = code
        results.extra_info.iteration_count = stream.last.iter if stream.last else None
        if reason:
            config.load_solutions = config.raise_exception_on_nonoptimal_result = False
            results.solution_status = pyomo_ipopt.SolutionStatus.noSolution
            results.termination_condition = (
                pyomo_ipopt.TerminationCondition.interrupted
                if reason == "cancelled"
                else pyomo_ipopt.TerminationCondition.maxTimeLimit
            )
            results.extra_info.status = reason
            results.extra_info.iterate_recovered = False
            return

        data = self._parse_ipopt_output(results.solver_log)
        results.extra_info.iteration_count = data.pop(
            "iters", results.extra_info.iteration_count
        )
        results.timing_info.update(data.pop("cpu_seconds", {}))
        results.extra_info.update(data)
        sol = Path(basename + ".sol")
        if sol.exists():
            with sol.open(encoding="utf-8") as handle:
                solution = pyomo_ipopt.parse_asl_sol_file(handle)
        else:
            solution = pyomo_ipopt.ASLSolFileData()
        results.solution_loader = pyomo_ipopt.IpoptSolutionLoader(
            sol_data=solution, nl_info=nl_info, pyomo_model=model
        )
        pyomo_ipopt.asl_solve_code_to_solution_status(solution, results)
