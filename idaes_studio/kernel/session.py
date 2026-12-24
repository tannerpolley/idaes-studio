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
"""Single-writer model session and RPC dispatch for a trusted Studio project."""

from concurrent.futures import Future
from contextlib import contextmanager, nullcontext, redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from io import StringIO
import os
from pathlib import Path
import signal
import sys
from threading import Lock, Thread, current_thread, main_thread
from uuid import uuid4

import pyomo.environ as pyo
from pydantic import BaseModel

import idaes
from idaes_studio.adapters.catalog import catalog_search
from idaes_studio.adapters.conserved import branch_flags, copy_branches
from idaes_studio.adapters.diagnostics import run_diagnostics
from idaes_studio.adapters.introspect import (
    ProjectionCache,
    _matches,
    inspect_model,
    model_dof,
)
from idaes_studio.adapters.pipeline import initialize_flowsheet, run_solve_pipeline
from idaes_studio.contracts import mcp_io as io
from idaes_studio.contracts.events import SolveIteration, SolveStageChanged
from idaes_studio.contracts.kernel_msgs import KernelEvent, KernelResponse, WorkerHello
from idaes_studio.contracts.ops import PatchRequest, PatchResult
from idaes_studio.workspace import (
    FlowsheetDocument,
    code_fingerprint,
    compute_struct_hash,
    export_python,
    load_custom_module,
    load_flowsheet,
    save_flowsheet_atomic,
)
from idaes_studio.databank.epcsaft_store import property_engines, register_library
from idaes_studio.workspace.project import project_path
from idaes_studio.workspace.schema import edit_solver_config, solver_options

from .builder import build_model, build_structure
from .checkpoint import (
    apply_partial_warm_start,
    capture_checkpoint,
    restore_checkpoint,
    variables_in,
)
from .compounds import CompoundChange, CompoundInUse
from .solver_runtime import SolverRuntime
from .specs import (
    apply_specs,
    assigned_bounds,
    detect_spec_drift,
    limit_warnings,
    restore_bounds,
)

_SECTIONS = {
    "property_package": "property_packages",
    "reaction_package": "reaction_packages",
    "unit": "units",
    "arc": "arcs",
}
_SETTINGS = {
    "update_canvas_layout": "canvas",
    "update_solver_config": "solver",
    "update_init_config": "initialization",
}
_ALIASES = {
    "apply_flowsheet_patch": "apply_patch",
    "initialize_flowsheet": "initialize",
    "solve_flowsheet": "solve",
}


class _Fault(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _edit(doc, ops):
    """Edit detached JSON. Validate the complete batch before touching Pyomo."""
    data = doc.model_dump()
    opt = data["optimization"]
    structural = False
    for op in ops:
        kind = op.op
        action, section = kind.split("_", 1)
        if section in _SECTIONS:
            structural = True
            group = data[_SECTIONS[section]]
            if (op.name in group) == (action == "add"):
                raise ValueError(f"Cannot {action} {section} {op.name!r}")
            if action == "remove":
                del group[op.name]
            elif action == "update":
                group[op.name]["config"].update(op.config)
            else:
                group[op.name] = op.model_dump(exclude={"op", "name"})
        elif kind == "update_solver_config":
            data["solver"] = edit_solver_config(data["solver"], op.config)
        elif kind in _SETTINGS:
            data[_SETTINGS[kind]].update(
                op.layout if section == "canvas_layout" else op.config
            )
        elif kind == "set_mode":
            data["mode"] = op.mode
        elif kind == "set_objective":
            opt["objective"] = op.model_dump()
        elif section == "decision":
            target_key = op.target.removeprefix("fs.")
            if action == "remove":
                retained = [
                    item
                    for item in opt["decisions"]
                    if item.removeprefix("fs.") != target_key
                ]
                if len(retained) == len(opt["decisions"]):
                    raise ValueError(f"Unknown decision {op.target}")
                opt["decisions"] = retained
            elif any(
                item.removeprefix("fs.") == target_key for item in opt["decisions"]
            ):
                raise ValueError(f"Duplicate decision {op.target}")
            else:
                opt["decisions"].append(op.target)
        elif kind == "add_inequality":
            opt["inequalities"].append(op.model_dump())
        elif kind in ("remove_inequality", "remove_spec"):
            if kind == "remove_spec":
                parent, field, key, value = data, "specs", "target", op.target
            else:
                parent, field, key, value = opt, "inequalities", "name", op.name
            retained = [
                item
                for item in parent[field]
                if item[key].removeprefix("fs.") != value.removeprefix("fs.")
            ]
            if len(retained) == len(parent[field]):
                raise ValueError(f"Unknown {section} {value}")
            parent[field] = retained
        else:
            data["specs"].append(op.model_dump())
    return FlowsheetDocument.model_validate(data), structural


@contextmanager
def _transaction(model, checkpoint, *, rollback_only=False):
    """Undo additions, detachments and numerical edits if publication fails."""
    components = {
        id(c): (c.parent_block(), c.local_name, c) for c in model.component_objects()
    }
    # model_serializer stores evaluated bounds only.
    bounds = [(v, assigned_bounds(v)) for v in model.component_data_objects(pyo.Var)]
    overrides = model._studio_overrides
    origins = model._studio_tracker.origins.copy()
    failed = False
    try:
        yield
    except BaseException:
        failed = True
        raise
    finally:
        if failed or rollback_only:
            for c in reversed(list(model.component_objects())):
                if id(c) not in components:
                    c.parent_block().del_component(c)
            for parent, name, c in components.values():
                if c.parent_block() is None:
                    parent.add_component(name, c)
            model._studio_overrides = overrides
            model._studio_tracker.origins = origins
            restore_checkpoint(model, checkpoint)
            for var, assigned in bounds:
                restore_bounds(var, assigned)


@contextmanager
def _deadline(seconds):
    # The worker executes Python only on the main (control) thread.
    if current_thread() is not main_thread():
        raise RuntimeError("Kernel Python requires the main thread")

    def timeout(*_):
        raise TimeoutError("Kernel Python execution timed out")

    previous = signal.signal(signal.SIGALRM, timeout)
    timer = signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, *timer)
        signal.signal(signal.SIGALRM, previous)


class KernelSession:
    def __init__(
        self,
        project_dir,
        *,
        allow_exec=False,
        generation=0,
        rev=0,
        state_seq=0,
        on_event=None,
    ):
        self.project_dir = Path(project_dir).resolve()
        self.allow_exec = allow_exec
        self.hello = WorkerHello(
            type="hello",
            pid=os.getpid(),
            generation=generation,
            version=idaes.__version__,
        )
        self.rev, self.state_seq = rev, state_seq
        self.document = load_flowsheet(project_path(self.project_dir, "flowsheet.yaml"))
        self._signature = code_fingerprint(self.project_dir)
        self.struct_hash = compute_struct_hash(self.document, self._signature)
        register_library()
        self.model = build_model(self.document, self.project_dir)
        self._cache = self._capture(
            self.model, self.document, self.rev, self.state_seq, self.struct_hash
        )
        self.runtime = SolverRuntime(self.project_dir, on_progress=self._progress)
        self.snapshots = self.runtime.store
        self._on_event = on_event
        self._seq = 0
        self._lock = Lock()
        self._job_id = self._thread = None
        self._cancel_pending = False

    @staticmethod
    def _capture(model, doc, rev, state_seq, struct_hash, **kwargs):
        return ProjectionCache.capture(
            model,
            origins=model._studio_tracker.origins,
            rev=rev,
            state_seq=state_seq,
            struct_hash=struct_hash,
            mode=doc.mode,
            **kwargs,
        )

    def _publish_state(self, model):
        cache = self._capture(
            model, self.document, self.rev, self.state_seq + 1, self.struct_hash
        )
        self.model = model
        self.state_seq += 1
        self._cache = cache

    @property
    def projection(self):
        return self._cache.read(stale_while_running=self._job_id is not None)

    def _metadata(self):
        return dict(
            rev=self.rev, state_seq=self.state_seq, struct_hash=self.struct_hash
        )

    def apply_patch(self, request: PatchRequest):
        layout = all(op.op == "update_canvas_layout" for op in request.ops)
        if not layout and request.expected_rev != self.rev:
            raise _Fault(
                "REV_CONFLICT",
                f"Expected revision {request.expected_rev}, current {self.rev}",
            )
        doc, structural = _edit(self.document, request.ops)
        compounds = CompoundChange(self.document, doc)
        change = structural or any(op.op not in _SETTINGS for op in request.ops)
        rev, seq = self.rev + int(not layout), self.state_seq + int(change)
        struct_hash = compute_struct_hash(doc, self._signature)
        before = model_dof(self.model)
        model = self.model
        # custom_scaling belongs on a new model, so rebuild one that lacks it.
        unscaled = model._studio_overrides.unscaled
        structural = structural or bool(change and unscaled)
        summary = {"ops": [op.op for op in request.ops], "rebuilt": structural}
        checkpoint = capture_checkpoint(model) if change else None
        if structural:
            hooks = self.model._studio_hooks
            try:
                if compounds.changes:
                    compounds.apply(
                        lambda d: build_structure(d, self.project_dir, hooks=hooks)
                    )
                model = build_model(doc, self.project_dir, hooks=hooks)
                # Values of an unscaled model must not replace the hook's start.
                if not unscaled:
                    summary["warm_start"] = apply_partial_warm_start(model, checkpoint)
                    model._studio_solved = self.model._studio_solved
            except CompoundInUse:
                raise
            except Exception as exc:
                raise _Fault("BUILD_ERROR", str(exc)) from exc
        undo = (
            _transaction(model, checkpoint, rollback_only=request.dry_run)
            if change and model is self.model
            else nullcontext()
        )
        with undo:
            if change and not structural:
                values = {
                    op.target.removeprefix("fs.")
                    for op in request.ops
                    if op.op == "set_spec"
                }
                apply_specs(model, doc, changed_values=values)
            after = model_dof(model)
            # Moving equipment must not repeat a warning about a specification.
            # A released decision no longer warns but can still hold scaling back.
            warnings = []
            if change:
                warnings += model._studio_overrides.unscaled or limit_warnings(
                    model, doc
                )
            if after < 0 or (doc.mode == "simulate" and after):
                warnings.append(
                    f"Model has {after} degrees of freedom in {doc.mode} mode"
                )
            if compounds.changes:
                summary["removed_specs"] = compounds.removed
                summary["unspecified"] = compounds.unspecified if after > 0 else []
            result = PatchResult(
                ok=True,
                rev=self.rev if request.dry_run else rev,
                state_seq=self.state_seq if request.dry_run else seq,
                struct_hash=struct_hash,
                dry_run=request.dry_run,
                dof_before=before,
                dof_after=after,
                warnings=warnings,
                diff_summary=summary,
            )
            if not request.dry_run:
                _INCREMENTAL_SAFE_OPS = {
                    "unfix_spec",
                    "set_bounds",
                    "add_decision",
                    "update_canvas_layout",
                    "update_solver_config",
                    "update_init_config",
                }
                values_changed = structural or any(
                    op.op not in _INCREMENTAL_SAFE_OPS for op in request.ops
                )
                cache = self._capture(
                    model,
                    doc,
                    rev,
                    seq,
                    struct_hash,
                    previous=None if structural else self.projection,
                    values_changed=values_changed,
                )
                # Last fallible operation. No provisional YAML is ever visible.
                save_flowsheet_atomic(self.project_dir, doc)
                self.document, self.model, self._cache = doc, model, cache
                self.rev, self.state_seq, self.struct_hash = rev, seq, struct_hash
            return result

    def _exec(self, params):
        if not self.allow_exec:
            raise _Fault("EXEC_DISABLED", "Start the kernel with --allow-exec")
        request = io.ExecKernelPythonInput.model_validate(params)
        # A numerical checkpoint alone cannot undo del_component or an expression
        # rewrite. Execute against a detached Pyomo snapshot and publish on success.
        model = self.model.clone()
        namespace = {"m": model, "model": model, "fs": model.fs, "pyo": pyo}
        stdout, stderr = StringIO(), StringIO()
        try:
            with (
                redirect_stdout(stdout),
                redirect_stderr(stderr),
                _deadline(request.timeout_s),
            ):
                exec(compile(request.code, "<kernel>", "exec"), namespace)
        finally:
            sys.stdout.write(stdout.getvalue())
            sys.stderr.write(stderr.getvalue())
            sys.stdout.flush()
            sys.stderr.flush()
        result = io.ExecKernelPythonOutput(
            stdout=stdout.getvalue(),
            stderr=stderr.getvalue(),
            result=namespace.get("result"),
            spec_drift=detect_spec_drift(model, self.document),
        )
        if request.commit_mode == "keep":
            self._publish_state(model)
        return result

    def _cached_inspection(self, request):
        view = self.projection
        target = "equations" if request.target == "constraints" else request.target
        if target not in (
            "variables",
            "equations",
            "streams",
            "all",
            "status",
            "topology",
        ):
            raise ValueError(f"Unknown inspection target {target}")
        total = 0
        for key in ("variables", "equations", "streams"):
            rows = []
            if target in (key, "all"):
                for item in getattr(view, key):
                    if _matches(item, request.filters):
                        if request.offset <= total < request.offset + request.limit:
                            rows.append(item)
                        total += 1
            setattr(view, key, rows)
        return io.InspectModelOutput(
            projection=view, offset=request.offset, total=total
        )

    def _dispatch(self, method, params):
        if method == "hello":
            return self.hello
        if method == "status":
            view = self.projection
            return dict(
                **self._metadata(),
                mode=view.mode,
                dof=view.dof,
                job_id=self._job_id,
                stale_while_running=view.stale_while_running,
                generation=self.hello.generation,
                pid=self.hello.pid,
            )
        if method == "get_projection":
            return self.projection
        if method == "cancel_job":
            job_id = io.CancelJobInput.model_validate(params).job_id
            cancelled = False
            if job_id == self._job_id:
                cancelled = self.runtime.cancel_active_job(job_id)
                if not cancelled and self.runtime.job_id is None and not self._started:
                    self._cancel_pending = cancelled = True
            return io.CancelJobOutput(job_id=job_id, cancelled=cancelled)
        if method == "inspect_model":
            req = io.InspectModelInput.model_validate(params)
            if self._job_id:
                return self._cached_inspection(req)
            return inspect_model(
                self.model,
                **req.model_dump(),
                **self._metadata(),
                mode=self.document.mode,
                origins=self.model._studio_tracker.origins,
            )
        if method == "run_diagnostics":
            req = io.RunDiagnosticsInput.model_validate(params)
            report = (
                self.projection.diagnostics
                if self._job_id
                else run_diagnostics(self.model, **req.model_dump())
            )
            return io.RunDiagnosticsOutput(
                report=report,
                rev=self.rev,
                state_seq=self.state_seq,
                stale_while_running=self._job_id is not None,
            )
        if self._job_id:
            raise _Fault("JOB_RUNNING", f"Job {self._job_id} is running")
        if method == "manifest":
            from idaes_studio.adapters.manifest import build_manifest

            return build_manifest(self.model, self.document, self.rev, self.struct_hash)
        if method == "apply_patch":
            return self.apply_patch(PatchRequest.model_validate(params))
        if method == "exec_kernel_python":
            return self._exec(params)
        if method == "snapshot_manage":
            actor = params.pop("actor", "kernel")
            req = io.SnapshotManageInput.model_validate(params)
            model = self.model.clone() if req.action == "restore" else self.model
            output = self.snapshots.manage(
                model,
                req,
                **self._metadata(),
                actor=actor,
                specs=self.document.model_dump()["specs"],
            )
            if req.action == "restore":
                model._studio_solved = True
                self._publish_state(model)
            return output
        if method == "catalog_search":
            req = io.CatalogSearchInput.model_validate(params)
            if (
                req.detail == "full"
                and project_path(self.project_dir, "custom").is_dir()
            ):
                load_custom_module("custom", self.project_dir)
            return catalog_search(**req.model_dump(), project_dir=self.project_dir)
        if method == "export_python":
            req = io.ExportPythonInput.model_validate(params)
            return export_python(self.project_dir, req.path, req.verify)
        if method == "export_values":
            return variables_in(capture_checkpoint(self.model))
        if method == "import_values":
            model = self.model.clone()
            report = apply_partial_warm_start(
                model, {"__metadata__": {"other": {"variables": params["variables"]}}}
            )
            model._studio_solved = True
            self._publish_state(model)
            return report
        raise ValueError(f"Unknown kernel method {method!r}")

    def _emit(self, event, payload):
        if self._on_event:
            try:
                self._on_event(
                    KernelEvent(
                        type="event",
                        event=event,
                        request_id=self._request_id,
                        payload=payload,
                    )
                )
            except ConnectionError:
                self.runtime.cancel_active_job()

    def _progress(self, progress):
        with self._lock:
            self._started = True
            if self._cancel_pending:
                self.runtime.cancel_active_job(self._job_id)
        self._emit("progress", progress)
        self._seq += 1
        common = dict(
            seq=self._seq,
            rev=self.rev,
            state_seq=self.state_seq,
            timestamp=datetime.now(timezone.utc),
            actor=self._actor,
            job_id=progress.job_id,
        )
        if progress.iterations:
            event = SolveIteration(
                type="solve_iteration", iterations=progress.iterations, **common
            )
        else:
            event = SolveStageChanged(
                type="solve_stage_changed", stage=progress.stage, **common
            )
        self._emit(event.type, event.model_dump(mode="json"))

    def _run_job(self, req):
        job = dict(
            job_id=self._job_id,
            actor=self._actor,
            timeout_s=req.timeout_s,
            property_engines=property_engines(self.document),
            **self._metadata(),
        )
        # Keep an unpublished job snapshot. S5 restores values on cancellation,
        # but a scaling or initialization hook can also add Pyomo components.
        model = self.model.clone()
        hooks = model._studio_tracker.runtime_hooks(model._studio_hooks)
        if isinstance(req, io.InitializeFlowsheetInput):

            def initialize(rt):
                rt.stage("initialize")
                with rt.legacy_ipopt():
                    stages = initialize_flowsheet(
                        model,
                        strategy=req.strategy,
                        targets=req.targets,
                        options=req.options,
                        hooks=hooks,
                    )
                for stage in stages:
                    rt.stage(stage)
                return "converged"

            run = self.runtime.solve(
                model,
                mode=self.document.mode,
                operation=initialize,
                targets=req.targets,
                **job,
            )
            output = io.InitializeFlowsheetOutput(
                job_id=run.job_id, status=run.status, stages=run.stages, error=run.error
            )
        else:
            mode = req.mode or self.document.mode
            if mode != self.document.mode:
                apply_specs(model, self.document.model_copy(update={"mode": mode}))
            branches = branch_flags(model)
            run = run_solve_pipeline(
                model,
                self.runtime,
                mode=mode,
                pipeline=req.pipeline,
                options={**solver_options(self.document.solver), **req.options},
                homotopy=req.homotopy,
                sweep=req.sweep,
                initialize=(
                    self.document.initialization if req.pipeline == "auto" else None
                ),
                hooks=hooks,
                **job,
            )
            output = io.SolveFlowsheetOutput(
                job_id=run.job_id, status=run.status, run=run, error=run.error
            )
        with self._lock:
            if run.status not in ("cancelled", "timeout"):
                if run.mode != self.document.mode:
                    copy_branches(model, branches, self.model)
                    apply_partial_warm_start(self.model, capture_checkpoint(model))
                    model = self.model
                if run.status == "converged":
                    if isinstance(req, io.SolveFlowsheetInput):
                        model._studio_solved = True
                    elif not req.targets:
                        model._studio_solved = False
                self._publish_state(model)
        return output

    def _start_job(self, request, method, params, respond):
        if self._job_id:
            raise _Fault("JOB_RUNNING", f"Job {self._job_id} is running")
        job_id = params.pop("job_id", None) or uuid4().hex
        self._actor = params.pop("actor", "kernel")
        if not isinstance(job_id, str) or not isinstance(self._actor, str):
            raise ValueError("Job ID and actor must be strings")
        if method == "initialize":
            params = {**self.document.initialization, **params}
            req = io.InitializeFlowsheetInput.model_validate(params)
        else:
            req = io.SolveFlowsheetInput.model_validate(params)
        self._job_id = job_id
        self._request_id = request.request_id
        self._started = self._cancel_pending = False

        def run():
            try:
                output = self._run_job(req)
                reply = _response(request, output)
            except (Exception, SystemExit, KeyboardInterrupt) as exc:
                reply = _failure(request, exc)
            with self._lock:
                self._job_id = None
                self._emit(
                    "job_finished",
                    (
                        reply.result
                        if reply.ok
                        else dict(
                            job_id=job_id,
                            status="failed",
                            error=reply.error.model_dump(),
                        )
                    ),
                )
            if req.wait:
                respond(reply)

        self._thread = Thread(target=run, name="studio-job")
        self._thread.start()
        if not req.wait:
            respond(_response(request, dict(job_id=job_id, status="running")))

    def submit(self, request, respond):
        """Deliver one reply. Only runtime jobs defer it to the worker thread."""
        method = _ALIASES.get(request.method, request.method)
        params = request.params.copy()
        with self._lock:
            try:
                if method in ("solve", "initialize"):
                    self._start_job(request, method, params, respond)
                    return
                reply = _response(request, self._dispatch(method, params))
            except (Exception, SystemExit, KeyboardInterrupt) as exc:
                reply = _failure(request, exc)
        respond(reply)

    def handle(self, request):
        future = Future()
        self.submit(request, future.set_result)
        return future.result()

    def close(self):
        with self._lock:
            self._cancel_pending = True
            self.runtime.cancel_active_job()
        if self._thread is not None:
            self._thread.join()


def _response(request, result):
    if isinstance(result, BaseModel):
        result = result.model_dump(mode="json")
    return KernelResponse(
        type="response", request_id=request.request_id, ok=True, result=result
    )


def _failure(request, exc):
    if isinstance(exc, _Fault):
        code = exc.code
    elif isinstance(
        exc, (ValueError, KeyError, TypeError, AttributeError, SyntaxError)
    ):
        code = "VALIDATION_ERROR"
    else:
        code = "INTERNAL_ERROR"
    return KernelResponse(
        type="response",
        request_id=request.request_id,
        ok=False,
        error=dict(code=code, message=str(exc) or type(exc).__name__),
    )
