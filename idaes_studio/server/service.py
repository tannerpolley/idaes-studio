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
"""Single writer shared by the HTTP, MCP and filesystem entry points."""

import asyncio
from collections import deque
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from anyio import CancelScope
from pydantic import ValidationError

from idaes_studio.contracts import (
    StudioManifest,
    ExampleSummary,
    ExamplesListOutput,
    LoadExampleInput,
    LoadExampleOutput,
    JobProgress,
    ModelProjection,
    PatchRequest,
    PatchResult,
)
from idaes_studio.contracts import mcp_io as io
from idaes_studio.examples import cache, catalog
from idaes_studio.limits import FIXED_OUT_OF_BOUNDS_CODE
from idaes_studio.workspace import (
    code_fingerprint,
    list_project_files,
    load_flowsheet,
    save_flowsheet_atomic,
)
from idaes_studio.workspace.project import project_path

from .supervisor import KernelSupervisor, StudioError, result
from .watcher import WorkspaceWatcher
from .ws import EventHub

UNDO_DEPTH = 50


def _input(model, request, fields):
    if request is not None and fields:
        raise ValueError("Supply a request or keyword fields")
    return model.model_validate(request if request is not None else fields)


def _solve_facts(run):
    """SolveFinished fields that describe the flowsheet solve itself."""
    if run is None:
        return {}
    stopped = run.status in ("cancelled", "timeout")
    # A run that ended with an exception has no termination condition. After that, or
    # a stop outside the primary solve, the last IPOPT row can belong to an
    # initialization subproblem. An error alone can explain how the solver ended.
    measured = (
        run.termination_condition is not None
        and (not stopped or run.stages[-1:] == ["primary"])
    )
    # The record counts only the last IPOPT call, so it is the run's count only
    # when there was a single one.
    single = run.stages.count("primary") == 1 and "homotopy" not in run.stages
    return dict(
        termination_condition=run.termination_condition,
        iterations=run.iterations if measured and single else None,
        primal_infeasibility=run.max_residual if measured and not stopped else None,
        iterate_recovered=run.iterate_recovered
        and run.status in ("failed", "infeasible"),
    )


class StudioService:
    """Tools accept S0 inputs or keyword fields and return detached S0 outputs."""

    def __init__(self, project_dir, *, allow_exec=False, enable_watcher=True):
        self.project_dir = Path(project_dir).resolve()
        self.allow_exec = allow_exec
        self.hub = EventHub()
        self.supervisor = KernelSupervisor(self.project_dir, allow_exec=allow_exec)
        self.watcher = WorkspaceWatcher(self) if enable_watcher else None
        self._writer = asyncio.Lock()
        self._job = self.active_job = self.latest_run = None
        self._last_finished = None
        # Revision at which the values now held last converged, if they did.
        self._results_rev = None
        self._undo_stack = deque(maxlen=UNDO_DEPTH)
        self._redo_stack = deque(maxlen=UNDO_DEPTH)
        self._manifest = self._manifest_key = None
        self.mcp_clients = set()
        self._example_id = self.loaded_fingerprint = None
        self._transfers = self._transfers_key = None

    async def start(self):
        loop = asyncio.get_running_loop()
        self.supervisor.on_event = lambda ev: loop.call_soon_threadsafe(
            self._progress, ev
        )
        await self.supervisor.start()
        self.loaded_fingerprint = code_fingerprint(self.project_dir)
        self._publish(self.supervisor.projection, self.supervisor.document)
        if self.watcher:
            await self.watcher.start()

    async def close(self):
        try:
            if self.active_job:
                await self.cancel_job(job_id=self.active_job.job_id)
                await self.wait_for_job()
            if self.watcher and hasattr(self.watcher, "_task"):
                await self.watcher.close()
        finally:
            await self.supervisor.close()

    @property
    def rev(self):
        return self.hub.rev

    @property
    def state_seq(self):
        return self.hub.state_seq

    def _publish(self, view, document):
        self.document = document
        view.topology["optimization"] = document.optimization.model_dump(mode="json")
        # Follow the loaded model, not later edits to hooks.py on disk.
        key = self.supervisor.generation, self.loaded_fingerprint
        if self._transfers_key != key:
            self._transfers = catalog.shipped_transfers(self.project_dir)
            self._objective_units = catalog.shipped_objective_units(self.project_dir)
            self._transfers_key = key
        catalog.label_objective(document, view.topology, self._objective_units)
        view.topology["canvas"] = catalog.display_canvas(
            document, view.topology, self._transfers
        )
        view.topology["solver"] = document.solver
        self._cache = view.model_dump_json()
        self.hub.rev, self.hub.state_seq = view.rev, view.state_seq
        self._status = dict(
            generation=self.supervisor.generation,
            pid=self.supervisor.pid,
            project=document.name,
            struct_hash=view.struct_hash,
            dof=view.dof,
            mode=view.mode,
        )

    async def _refresh(self, actor, diff=None, *, edited=False):
        view = ModelProjection.model_validate(
            await self.supervisor.request("get_projection")
        )
        doc = load_flowsheet(self.project_dir) if edited else self.document
        if not edited:
            # New values at the same revision: the last outcome no longer applies.
            self._last_finished = self._results_rev = None
        changed = view.struct_hash != self._status["struct_hash"]
        self._publish(view, doc)
        if changed:
            self.hub.emit("topology_changed", actor, struct_hash=view.struct_hash)
        self.hub.emit(
            "model_state_updated", actor, dof=view.dof, diff_summary=diff or {}
        )

    @asynccontextmanager
    async def _write(self):
        def require_idle():
            if self.active_job:
                raise StudioError(
                    "JOB_RUNNING",
                    "A Studio job is running",
                    job_id=self.active_job.job_id,
                )

        require_idle()
        async with self._writer:
            require_idle()
            # A disconnected client must not interrupt cache publication after
            # the kernel has already committed a change.
            with CancelScope(shield=True):
                yield

    def _log(self, actor, message, **diff):
        self.hub.emit("activity_logged", actor, message=message, diff_summary=diff)

    async def get_activity(self):
        return [event.model_dump(mode="json") for event in self.hub.activity]

    async def get_status(self):
        return dict(
            **self._status,
            rev=self.rev,
            state_seq=self.state_seq,
            seq=self.hub.seq,
            undo_depth=len(self._undo_stack),
            redo_depth=len(self._redo_stack),
            alive=self.supervisor.alive,
            stale_while_running=self.active_job is not None,
            active_job=self.active_job.model_dump() if self.active_job else None,
            mcp_clients=sorted(self.mcp_clients),
            last_finished=(
                self._last_finished.model_dump(mode="json")
                if self._last_finished
                else None
            ),
        )

    async def get_projection(self):
        view = ModelProjection.model_validate_json(self._cache)
        view.stale_while_running = self.active_job is not None
        return view

    get_model = get_projection

    async def get_manifest(self):
        async with self._writer:
            key = self._status["struct_hash"], self.supervisor.generation
            if self.active_job and self._manifest is None:
                raise StudioError("JOB_RUNNING", "A Studio job is running")
            if not self.active_job and self._manifest_key != key:
                self._manifest = StudioManifest.model_validate(
                    await self.supervisor.request("manifest")
                )
                self._manifest_key = key
            return self._manifest.model_copy(update={"rev": self.rev}, deep=True)

    async def get_diagnostics(self):
        view = await self.get_projection()
        return io.RunDiagnosticsOutput(
            report=view.diagnostics,
            rev=view.rev,
            state_seq=view.state_seq,
            stale_while_running=view.stale_while_running,
        )

    async def call_tool(self, name, arguments, *, actor):
        """JSON dispatch for MCP. Never expose arbitrary service attributes."""
        if name not in io.TOOL_MODELS:
            raise ValueError("Unknown Studio tool")
        try:
            request = io.TOOL_MODELS[name][0].model_validate(arguments)
            response = await getattr(self, name)(request, actor=actor)
            return response.model_dump(mode="json")
        except StudioError as exc:
            return {"error": exc.error.model_dump(mode="json")}
        except ValidationError as exc:
            return {"error": dict(code="VALIDATION_ERROR", message=str(exc))}

    async def apply_flowsheet_patch(self, request=None, *, actor="human", **fields):
        req = _input(PatchRequest, request, fields)
        async with self._write():
            layout = all(op.op == "update_canvas_layout" for op in req.ops)
            if not layout and req.expected_rev != self.rev:
                raise StudioError(
                    "REV_CONFLICT",
                    "Revision changed",
                    expected_rev=req.expected_rev,
                    rev=self.rev,
                )
            if not req.dry_run and not layout:
                previous = await self._history_entry()
            output = PatchResult.model_validate(
                await self.supervisor.request("apply_patch", req.model_dump())
            )
            if not req.dry_run:
                if not layout:
                    self._undo_stack.append(previous)
                    self._redo_stack.clear()
                output.diff_summary["unit_ids"] = [
                    op.name for op in req.ops if op.op.endswith("_unit")
                ]
                await self._refresh(actor, output.diff_summary, edited=True)
                if not layout:
                    self._example_id = None
                elif self._example_id:
                    try:
                        cache.write_canvas(self._example_id, self.document.canvas)
                    except OSError as exc:
                        self._log(
                            actor, "Could not cache example layout", error=str(exc)
                        )
                self._log(
                    actor, req.note or "Applied flowsheet patch", **output.diff_summary
                )
            return output

    async def _history_entry(self):
        values = await self.supervisor.request("export_values")
        return self.document, values, self._results_rev

    async def undo(self, *, actor="human"):
        return await self._restore("undo", self._undo_stack, self._redo_stack, actor)

    async def redo(self, *, actor="human"):
        return await self._restore("redo", self._redo_stack, self._undo_stack, actor)

    async def _restore(self, action, source, destination, actor):
        async with self._write():
            if not source:
                raise StudioError("VALIDATION_ERROR", f"Nothing to {action}")
            doc, values, results_rev = source[-1]
            current = await self._history_entry()
            before = self._status["dof"]
            save_flowsheet_atomic(self.project_dir, doc)
            try:
                await self._reload(False, actor, values=values, keep_history=True)
            except StudioError:
                save_flowsheet_atomic(self.project_dir, self.document)
                raise
            self._results_rev = results_rev
            source.pop()
            destination.append(current)
            proj = await self.get_projection()
            warnings = [
                w.message
                for w in (proj.diagnostics.warnings if proj and proj.diagnostics else [])
                if w.code == FIXED_OUT_OF_BOUNDS_CODE
            ]
            return PatchResult(
                ok=True,
                rev=self.rev,
                state_seq=self.state_seq,
                struct_hash=self._status["struct_hash"],
                dry_run=False,
                dof_before=before,
                dof_after=self._status["dof"],
                warnings=warnings,
                diff_summary={action: True},
            )

    async def reload_workspace(self, request=None, *, actor="human", **fields):
        req = _input(io.ReloadWorkspaceInput, request, fields)
        async with self._write():
            # A watcher batch may have queued behind the staging transaction.
            if (
                actor == "watcher"
                and code_fingerprint(self.project_dir) == self.loaded_fingerprint
            ):
                return None
            return await self._reload(req.preserve_values, actor)

    async def _reload(self, preserve_values, actor, *, keep_history=False, **kwargs):
        try:
            report = await self.supervisor.reload_workspace(preserve_values, **kwargs)
        except StudioError as exc:
            self._log(actor, "Workspace reload failed", error=exc.error.model_dump())
            raise
        self._example_id = None
        if not report.loaded:
            # None of the earlier values survived.
            self._last_finished = self._results_rev = None
        self.loaded_fingerprint = code_fingerprint(self.project_dir)
        if not keep_history:
            self._undo_stack.clear()
            self._redo_stack.clear()
        self._publish(self.supervisor.projection, self.supervisor.document)
        self.hub.emit(
            "workspace_reloaded",
            actor,
            generation=report.generation,
            loaded=report.loaded,
            missing=report.missing,
        )
        self._log(actor, "Reloaded workspace", generation=report.generation)
        return report

    async def list_examples(self):
        examples = []
        # The first ePC-SAFT capability test loads the Engine.
        for recipe in await asyncio.to_thread(catalog.available):
            meta = cache.metadata(recipe) or {}
            examples.append(
                ExampleSummary(
                    id=recipe.id,
                    title=recipe.title,
                    description=recipe.description,
                    category=recipe.category,
                    ecosystem=recipe.ecosystem,
                    solved=bool(meta),
                    preview=bool(meta) and cache.read_preview_path(recipe.id) is not None,
                    units=meta.get("units"),
                    streams=meta.get("arcs"),
                    thermodynamics=meta.get("thermodynamics", []),
                    max_residual=meta.get("max_residual"),
                    solve_time_s=meta.get("solve_time_s"),
                )
            )
        return ExamplesListOutput(examples=examples)

    def example_preview_path(self, example_id: str) -> Path | None:
        if example_id not in {recipe.id for recipe in catalog.available()}:
            return None
        return cache.read_preview_path(example_id)

    async def load_example(self, request=None, *, actor="human", **fields):
        req = _input(LoadExampleInput, request, fields)
        recipe = next((r for r in catalog.available() if r.id == req.id), None)
        if recipe is None:
            raise StudioError(
                "VALIDATION_ERROR", f"Unknown or unavailable example {req.id}"
            )
        async with self._write():
            meta = cache.metadata(recipe)
            values = cache.read_values(recipe, meta)
            root = self.project_dir
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
            name = self.document.name.replace("/", "_").replace("\\", "_")
            backup = project_path(root, f".idaes-studio/backups/{stamp}-{name}")
            staging = project_path(root, ".idaes-studio/staging")
            names = ("flowsheet.yaml", "hooks.py", "custom", "snapshots")
            try:
                staging.mkdir(parents=True, exist_ok=True)
                with TemporaryDirectory(dir=staging) as tmp:
                    stage = Path(tmp)
                    catalog.stage(recipe, stage)
                    backup.mkdir(parents=True)
                    moved, installed = [], []
                    try:
                        for name in names:
                            path = project_path(root, name)
                            if path.exists():
                                path.rename(backup / name)
                                moved.append(name)
                            if (stage / name).exists():
                                (stage / name).rename(path)
                                installed.append(name)
                        report = await self._reload(False, actor, values=values)
                    except BaseException:
                        for name in installed:
                            (root / name).rename(stage / name)
                        for name in moved:
                            (backup / name).rename(root / name)
                        raise
            except StudioError:
                raise
            except Exception as exc:
                raise StudioError("BUILD_ERROR", str(exc)) from exc
            self._example_id = recipe.id
            self.latest_run = self._last_finished = self._results_rev = None
            view = self.supervisor.projection
            solved = (
                values is not None
                and not report.missing
                and view.dof == 0
                and cache.max_residual(view)
                <= meta["max_residual"] * (1 + 1e-9) + 1e-12
            )
            if solved:
                self._results_rev = self.rev
                self._last_finished = self.hub.emit(
                    "solve_finished",
                    actor,
                    job_id=f"example:{recipe.id}",
                    status="converged",
                    error=None,
                    results_rev=self._results_rev,
                )
                self._log(
                    actor,
                    f"Loaded solved example {recipe.title} (recorded solve: optimal, max residual {meta['max_residual']:.3g})",
                )
            else:
                self._log(actor, f"Loaded example {recipe.title}")
            return LoadExampleOutput(
                id=recipe.id,
                rev=self.rev,
                state_seq=self.state_seq,
                solved=solved,
                missing=report.missing,
                backup=str(backup.relative_to(root)),
                needs_layout=not self.document.canvas.get("positions"),
            )

    async def catalog_search(self, request=None, *, actor="human", **fields):
        req = _input(io.CatalogSearchInput, request, fields)
        async with self._writer:
            return io.CatalogSearchOutput.model_validate(
                await self.supervisor.request("catalog_search", req.model_dump())
            )

    async def inspect_model(self, request=None, *, actor="human", **fields):
        req = _input(io.InspectModelInput, request, fields)
        async with self._writer:
            output = io.InspectModelOutput.model_validate(
                await self.supervisor.request("inspect_model", req.model_dump())
            )
            if req.target in ("status", "topology", "all"):
                output.projection.topology["optimization"] = (
                    self.document.optimization.model_dump()
                )
            return output

    async def run_diagnostics(self, request=None, *, actor="human", **fields):
        req = _input(io.RunDiagnosticsInput, request, fields)
        if self.active_job:
            return await self.get_diagnostics()
        async with self._writer:
            if self.active_job:
                return await self.get_diagnostics()
            output = io.RunDiagnosticsOutput.model_validate(
                await self.supervisor.request("run_diagnostics", req.model_dump())
            )
            if req.scope == "model":
                view = await self.get_projection()
                stored = view.diagnostics
                if (
                    req.checks == ["property_reference"]
                    and stored is not None
                    and (view.rev, view.state_seq) == (output.rev, output.state_seq)
                ):
                    # This check adds its rows. The other findings still hold.
                    own = ("property_reference", "property_reference_failed")
                    stored.warnings = [w for w in stored.warnings if w.code not in own]
                    stored.warnings += [
                        w for w in output.report.warnings if w.code in own
                    ]
                    stored.property_checks = output.report.property_checks
                    output.report = stored
                view.diagnostics = output.report
                self._publish(view, self.document)
                self.hub.emit("diagnostics_updated", actor, report=output.report)
            return output

    async def initialize_flowsheet(self, request=None, *, actor="human", **fields):
        return await self._start_job(
            "initialize_flowsheet",
            _input(io.InitializeFlowsheetInput, request, fields),
            actor,
        )

    async def solve_flowsheet(self, request=None, *, actor="human", **fields):
        return await self._start_job(
            "solve_flowsheet", _input(io.SolveFlowsheetInput, request, fields), actor
        )

    async def _start_job(self, method, req, actor):
        async with self._write():
            job_id = uuid4().hex
            params = req.model_dump(exclude_unset=True)
            params.update(wait=True, job_id=job_id, actor=actor)
            future = self.supervisor.client.submit(method, params)
            self.active_job = JobProgress(job_id=job_id, stage="Starting")
            self._actor = actor
            self.hub.emit(
                "solve_started",
                actor,
                job_id=job_id,
                mode=getattr(req, "mode", None) or self._status["mode"],
            )
            output = io.TOOL_MODELS[method][1]
            self._job = asyncio.create_task(
                self._complete_job(future, output, actor, job_id)
            )
        if req.wait:
            return await asyncio.shield(self._job)
        return output(job_id=job_id, status="running")

    def _progress(self, event):
        # The worker also emits pre-sequenced duplicates for direct IPC users.
        if event.event != "progress" or not self.active_job:
            return
        progress = event.payload
        if progress.job_id != self.active_job.job_id:
            return
        self.active_job = progress
        if progress.iterations:
            self.hub.iterations(progress.job_id, self._actor, progress.iterations)
        else:
            self.hub.emit(
                "solve_stage_changed",
                self._actor,
                job_id=progress.job_id,
                stage=progress.stage,
            )

    async def _complete_job(self, future, output, actor, job_id):
        facts = {}
        kind = "solve" if output is io.SolveFlowsheetOutput else "initialize"
        try:
            reply = await asyncio.wrap_future(future)
            await self.hub.finish_iterations()
            response = output.model_validate(result(reply))
            if isinstance(response, io.SolveFlowsheetOutput):
                self.latest_run = response.run
            if response.status not in ("cancelled", "timeout"):
                await self._refresh(actor)
            facts = _solve_facts(getattr(response, "run", None))
            if response.status == "converged" and not facts.get(
                "termination_condition"
            ):
                # A guided run can stop after preparation, without solving.
                kind = "initialize"
        except Exception as exc:
            error = (
                exc.error
                if isinstance(exc, StudioError)
                else io.ErrorDetail(code="INTERNAL_ERROR", message=str(exc))
            )
            response = output(job_id=job_id, status="failed", error=error)
        finally:
            self.active_job = None
        # The kernel runs a job on a copy, so a stopped run leaves the values alone.
        if response.status == "converged":
            self._results_rev = self.rev
        elif response.status not in ("cancelled", "timeout"):
            self._results_rev = None
        self._last_finished = self.hub.emit(
            "solve_finished",
            actor,
            job_id=job_id,
            status=response.status,
            error=response.error,
            kind=kind,
            results_rev=self._results_rev,
            **facts,
        )
        self._log(actor, f"Job {response.status}", job_id=job_id)
        return response

    async def wait_for_job(self):
        if self._job:
            return await asyncio.shield(self._job)

    async def cancel_job(self, request=None, *, actor="human", **fields):
        req = _input(io.CancelJobInput, request, fields)
        task = self._job
        output = io.CancelJobOutput.model_validate(
            await self.supervisor.request("cancel_job", req.model_dump())
        )
        if output.cancelled:
            await asyncio.shield(task)
            self._log(actor, "Cancelled job", job_id=req.job_id)
        return output

    async def snapshot_manage(self, request=None, *, actor="human", **fields):
        req = _input(io.SnapshotManageInput, request, fields).model_copy()
        async with self._write():
            if req.action == "save" and req.name is None:
                req.name = f"snapshot-{self.rev}-{uuid4().hex[:8]}"
            if req.action != "list":
                self._snapshot_path(req.name, saving=req.action == "save")
                if req.action == "diff":
                    self._snapshot_path(req.compare_to)
            output = io.SnapshotManageOutput.model_validate(
                await self.supervisor.request(
                    "snapshot_manage", dict(**req.model_dump(), actor=actor)
                )
            )
            if req.action == "restore":
                self._example_id = None
                await self._refresh(actor)
            if req.action not in ("list", "diff"):
                self._log(actor, f"Snapshot {req.action}", name=req.name)
            return output

    def _snapshot_path(self, name, *, saving=False):
        if not name or Path(name).name != name or name in (".", "..") or "\\" in name:
            raise StudioError("VALIDATION_ERROR", "Expected a single snapshot name")
        try:
            path = project_path(self.project_dir, f"snapshots/{name}.json.gz")
        except ValueError as exc:
            raise StudioError("VALIDATION_ERROR", str(exc)) from exc
        if saving and path.exists():
            raise StudioError("VALIDATION_ERROR", "Snapshot already exists")
        if not saving and not path.is_file():
            raise StudioError("VALIDATION_ERROR", "Snapshot not found")

    async def get_snapshot_projection(self, name):
        async with self._writer:
            self._snapshot_path(name)
            view = await asyncio.to_thread(self.supervisor.snapshot_projection, name)
            view.topology["optimization"] = self.document.optimization.model_dump()
            # The preview kernel ran the hooks.py now on disk.
            catalog.label_objective(
                self.document,
                view.topology,
                catalog.shipped_objective_units(self.project_dir),
            )
            return view

    async def export_python(self, request=None, *, actor="human", **fields):
        req = _input(io.ExportPythonInput, request, fields)
        async with self._write():
            output = io.ExportPythonOutput.model_validate(
                await self.supervisor.request("export_python", req.model_dump())
            )
            self._log(actor, "Exported Python", path=req.path)
            return output

    async def exec_kernel_python(self, request=None, *, actor="human", **fields):
        req = _input(io.ExecKernelPythonInput, request, fields)
        async with self._write():
            output = io.ExecKernelPythonOutput.model_validate(
                await self.supervisor.request("exec_kernel_python", req.model_dump())
            )
            if req.commit_mode == "keep":
                self._example_id = None
                await self._refresh(actor)
            self._log(actor, "Executed kernel Python", commit_mode=req.commit_mode)
            return output

    async def list_files(self):
        return await asyncio.to_thread(list_project_files, self.project_dir)

    async def read_file(self, path):
        if path not in await self.list_files():
            raise StudioError(
                "VALIDATION_ERROR", "File is outside the project or unavailable"
            )
        try:
            target = project_path(self.project_dir, path)
            return await asyncio.to_thread(target.read_text, encoding="utf-8")
        except (OSError, ValueError) as exc:
            raise StudioError("VALIDATION_ERROR", "Cannot preview this file") from exc
