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
"""Capture a steady operating point and supervise one disposable dynamics worker."""

import asyncio
from contextlib import suppress
import gzip
import json
import re
import sys
from time import monotonic
from uuid import uuid4
from zlib import error as CompressionError

from yaml import YAMLError

from ..server.supervisor import StudioError
from ..workspace import FlowsheetDocument, code_fingerprint, load_flowsheet
from ..workspace.project import atomic_write_text, project_path
from . import contracts as c
from .benchmark import template_yaml

DEADLINE = 600


def dynamics_for(service):
    if not hasattr(service, "_dynamics"):
        service._dynamics = DynamicsFacade(service)
    return service._dynamics


async def live_specification(supervisor):
    variables, active = {}, []
    for target in ("variables", "equations"):
        offset = 0
        while True:
            page = await supervisor.request(
                "inspect_model",
                dict(target=target, detail_level="full", limit=500, offset=offset),
            )
            projection = page["projection"]
            rows = projection[target]
            for row in rows:
                if target == "variables":
                    variables[row["name"]] = [row["fixed"], row["lb"], row["ub"]]
                elif row["active"]:
                    active.append(row["name"])
            offset += len(rows)
            if offset >= page["total"]:
                break
            if not rows:
                raise ValueError("Incomplete live model inspection")
    return dict(dof=projection["dof"], variables=variables, active=active)


class DynamicsFacade:
    def __init__(self, service):
        self.service = service
        self.task = None
        self.latest = None

    async def config(self) -> c.Config:
        s = self.service
        async with s._writer:
            return c.Config(
                rev=s.rev,
                state_seq=s.state_seq,
                struct_hash=s._status["struct_hash"],
                dynamic=s.document.dynamic,
                units=list(s.document.units),
                template_yaml=template_yaml(),
            )

    def _path(self, run_id, filename):
        if not re.fullmatch("[a-f0-9]{32}", run_id):
            raise StudioError("VALIDATION_ERROR", "Invalid dynamic run ID")
        try:
            return project_path(
                self.service.project_dir, f".idaes-studio/dynamics/{run_id}/{filename}"
            )
        except (ValueError, RuntimeError, OSError) as exc:
            raise StudioError("VALIDATION_ERROR", "Unsafe dynamic run path") from exc

    async def get_run(self, run_id: str) -> c.Run:
        path = self._path(run_id, "run.json")
        if self.latest and self.latest.run_id == run_id:
            return self.latest
        try:
            result = c.Run.model_validate_json(await asyncio.to_thread(path.read_bytes))
            if result.run_id != run_id:
                raise ValueError("Mismatched run ID")
            return result
        except (ValueError, OSError) as exc:
            raise StudioError(
                "VALIDATION_ERROR", "Unknown or invalid dynamic run"
            ) from exc

    def _checkpoint(self, name, doc, struct_hash):
        s = self.service
        s._snapshot_path(name)
        path = project_path(s.project_dir, f"snapshots/{name}.json.gz")
        with gzip.open(path, "rt", encoding="utf-8") as stream:
            data = json.load(stream)
        if (
            not isinstance(data, dict)
            or data.get("name") != name
            or data.get("struct_hash") != struct_hash
            or data.get("specs") != doc["specs"]
            or not isinstance(data.get("state"), dict)
        ):
            raise ValueError("Snapshot structure or ordered specifications differ")
        return data

    async def _capture(self, trial, action):
        s = self.service
        if (trial.rev, trial.state_seq) != (s.rev, s.state_seq):
            raise StudioError("REV_CONFLICT", "The steady operating point changed")
        doc = s.document.model_copy(deep=True)
        try:
            fingerprint = code_fingerprint(s.project_dir)
            saved = load_flowsheet(project_path(s.project_dir, "flowsheet.yaml"))
        except (OSError, ValueError, YAMLError, RuntimeError) as exc:
            raise StudioError("REV_CONFLICT", "Reload changed project sources") from exc
        if fingerprint != s.loaded_fingerprint or saved != doc:
            raise StudioError("REV_CONFLICT", "Reload changed project sources")
        if trial.dynamic is not None:
            doc.dynamic = trial.dynamic.model_copy(deep=True)
        if doc.dynamic is None:
            raise StudioError("VALIDATION_ERROR", "A dynamic plan is required")
        if isinstance(trial, c.StepInput):
            doc.dynamic.disturbances = [trial.step]
        document = FlowsheetDocument.model_validate(doc.model_dump()).model_dump(
            mode="json"
        )
        struct_hash = s._status["struct_hash"]
        values = checkpoint = live = None
        if trial.snapshot is None:
            values = await s.supervisor.request("export_values")
            live = await live_specification(s.supervisor)
        else:
            checkpoint = await asyncio.to_thread(
                self._checkpoint, trial.snapshot, document, struct_hash
            )
        return dict(
            action=action,
            project_dir=str(s.project_dir),
            document=document,
            rev=s.rev,
            state_seq=s.state_seq,
            struct_hash=struct_hash,
            snapshot=trial.snapshot,
            values=values,
            live=live,
            checkpoint=checkpoint,
            run_id=uuid4().hex,
        )

    async def seed(self, body: c.Trial) -> c.Seed:
        return await self._launch(body, "seed")

    async def run(self, body: c.RunInput) -> c.Run:
        return await self._launch(body, "run")

    async def step_test(self, body: c.StepInput) -> c.Run:
        return await self.run(body)

    async def _launch(self, trial, action):
        async with self.service._write():
            if self.task and not self.task.done():
                raise StudioError("JOB_RUNNING", "A dynamic job is running")
            try:
                request = await self._capture(trial, action)
                payload = json.dumps(request, allow_nan=False)
                if action == "run":
                    run_id = request["run_id"]
                    path = self._path(run_id, "input.json")
                    path.parent.mkdir(parents=True, mode=0o700)
                    await asyncio.to_thread(atomic_write_text, path, payload)
                    self.latest = c.Run(
                        **{
                            k: request[k]
                            for k in (
                                "rev",
                                "state_seq",
                                "snapshot",
                                "struct_hash",
                                "run_id",
                            )
                        },
                        dynamic=request["document"]["dynamic"],
                        status="running",
                        stage="seed",
                        seed=None,
                        time=[],
                        series=[],
                        metrics=[],
                        checks=None,
                        elapsed_s=0,
                        error=None,
                    )
                    await self._save(self.latest)
            except (
                ValueError,
                OSError,
                EOFError,
                RuntimeError,
                CompressionError,
            ) as exc:
                raise StudioError("VALIDATION_ERROR", str(exc)) from exc
            self.task = task = asyncio.create_task(self._monitor(payload, action))
        if action == "run" and not trial.wait:
            return self.latest
        return await asyncio.shield(task)

    async def _save(self, record):
        path = self._path(record.run_id, "run.json")
        # A cancelled write must finish before the terminal record replaces it.
        write = asyncio.create_task(
            asyncio.to_thread(atomic_write_text, path, record.model_dump_json())
        )
        try:
            await asyncio.shield(write)
        except asyncio.CancelledError:
            await write
            self.latest = record
            raise
        self.latest = record

    async def _monitor(self, payload, action):
        start = monotonic()
        status = "failed"
        try:
            return await asyncio.wait_for(self._worker(payload, action), DEADLINE)
        except asyncio.CancelledError:
            error = StudioError("CANCELLED", "Dynamics worker stopped at shutdown")
        except asyncio.TimeoutError:
            status = "timeout"
            error = StudioError("BUILD_ERROR", "Dynamic job deadline exceeded")
        except StudioError as exc:
            error = exc
        except Exception as exc:
            error = StudioError("BUILD_ERROR", str(exc) or "Dynamics worker failed")
        if action == "seed":
            raise error
        result = self.latest.model_copy(
            update=dict(
                status=status,
                elapsed_s=monotonic() - start,
                error=error.error,
            )
        )
        await self._save(result)
        return result

    async def _worker(self, payload, action):
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "idaes_studio.dynamics.worker",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            limit=64 * 1024 * 1024,
        )
        try:
            process.stdin.write(payload.encode())
            await process.stdin.drain()
            process.stdin.close()
            result = None
            async for line in process.stdout:
                event = json.loads(line)
                if "error" in event:
                    problem = c.Problem.model_validate(event["error"])
                    raise StudioError(problem.code, problem.message, **problem.details)
                if action == "seed":
                    result = c.Seed.model_validate(event["seed"])
                else:
                    result = c.Run.model_validate(event["run"])
                    if result.run_id != self.latest.run_id:
                        raise ValueError("Unexpected dynamic run ID")
                    if result.status == "running":
                        await self._save(result)
            code = await process.wait()
            if (
                code
                or result is None
                or (action == "run" and result.status == "running")
            ):
                raise StudioError(
                    "BUILD_ERROR",
                    "Dynamics worker exited without a result",
                    exit_code=code,
                )
            if action == "run":
                await self._save(result)
            return result
        finally:
            if process.returncode is None:
                with suppress(ProcessLookupError):
                    process.terminate()
                try:
                    await asyncio.wait_for(process.communicate(), 5)
                except asyncio.TimeoutError:
                    with suppress(ProcessLookupError):
                        process.kill()
                    await process.communicate()

    async def close(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
