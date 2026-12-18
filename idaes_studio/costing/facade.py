"""Transport-independent snapshots, isolated execution, and atomic editor saves."""

import asyncio
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import yaml
from pydantic import ValidationError
from .contracts import OPERATIONS, Saved


class CostingError(Exception):
    def __init__(self, status, code, message, field=None):
        super().__init__(message)
        self.status = status
        self.body = {"error": dict(code=code, message=message, field=field)}


def validation_error(exc):
    issue = exc.errors()[0]
    path = ".".join(str(part) for part in issue["loc"] if part != "body")
    return CostingError(422, "VALIDATION_ERROR", issue["msg"], path or None)


async def worker(operation, project, document, request, stamp):
    with TemporaryDirectory(prefix="tea-") as folder:
        root = Path(folder)
        data = dict(
            operation=operation,
            project=str(project),
            document=document.model_dump(mode="json"),
            request=request.model_dump(mode="json", exclude_unset=True),
            stamp=stamp,
        )
        (root / "input.json").write_text(json.dumps(data, allow_nan=False))
        checkout = str(Path(__file__).resolve().parents[2])
        env = dict(
            os.environ,
            PYTHONPATH=os.pathsep.join(
                filter(None, [checkout, os.environ.get("PYTHONPATH")])
            ),
        )
        with (root / "log").open("wb") as log:
            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                "-m",
                "idaes_studio.costing.worker",
                folder,
                cwd=folder,
                env=env,
                stdout=log,
                stderr=log,
            )
            try:
                status = await proc.wait()
            except asyncio.CancelledError:
                if proc.returncode is None:
                    proc.terminate()
                await proc.wait()
                raise
        if status:
            detail = (root / "log").read_text(errors="replace").strip().splitlines()
            raise CostingError(
                500,
                "WORKER_ERROR",
                detail[-1] if detail else "Worker exited without a result",
            )
        output = json.loads((root / "output.json").read_text())
        if "error" in output:
            raise CostingError(422, **output["error"])
        return OPERATIONS[operation][1].model_validate(output)


class CostingFacade:
    def __init__(self, service):
        self.service = service

    def check(self, expected, fingerprint):
        from ..workspace import code_fingerprint

        s = self.service
        if (
            s.rev != expected
            or fingerprint != s.loaded_fingerprint
            or code_fingerprint(s.project_dir) != fingerprint
        ):
            raise CostingError(
                409,
                "REV_CONFLICT",
                "Workspace changed. Reload before continuing.",
                "expected_rev",
            )

    async def call(self, operation, body, actor="human"):
        from ..server.supervisor import StudioError
        from ..workspace import (
            FlowsheetDocument,
            atomic_write_text,
            load_flowsheet,
            save_flowsheet_atomic,
        )

        s = self.service
        try:
            request = OPERATIONS[operation][0].model_validate(body)
            async with s._write():
                stamp = dict(rev=s.rev, state_seq=s.state_seq)
                fingerprint = s.loaded_fingerprint
                self.check(getattr(request, "expected_rev", s.rev), fingerprint)
                document = s.document.model_copy(deep=True)
            if operation != "save" or request.costing is not None:
                result = await worker(
                    operation, s.project_dir, document, request, stamp
                )
            async with s._write():
                self.check(stamp["rev"], fingerprint)
                if operation != "save":
                    return result
                path = s.project_dir / "flowsheet.yaml"
                previous = await s.supervisor.request("export_values")
                original = path.read_text(encoding="utf-8")
                try:
                    disk = load_flowsheet(original)
                except (ValueError, yaml.YAMLError):
                    disk = None
                if s.document != document or disk != document:
                    raise CostingError(
                        409, "REV_CONFLICT", "The flowsheet changed on disk."
                    )
                updated = FlowsheetDocument.model_validate(
                    {**document.model_dump(), "costing": request.costing}
                )
                save_flowsheet_atomic(s.project_dir, updated)
                try:
                    await s._reload(False, actor, values=previous, keep_history=True)
                except BaseException:
                    atomic_write_text(path, original)
                    raise
                s._undo_stack.append((document, previous))
                s._redo_stack.clear()
                return Saved(
                    rev=s.rev, state_seq=s.state_seq, costing=s.document.costing
                )
        except CostingError:
            raise
        except StudioError as exc:
            raise CostingError(
                409 if exc.code in ("REV_CONFLICT", "JOB_RUNNING") else 500,
                exc.code,
                str(exc),
            ) from exc
        except ValidationError as exc:
            raise validation_error(exc) from exc
        except Exception as exc:
            raise CostingError(500, "INTERNAL_ERROR", str(exc)) from exc
