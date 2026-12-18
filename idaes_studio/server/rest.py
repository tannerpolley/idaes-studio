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
"""Transport bindings for the Studio service and its S0 models."""

from fastapi import APIRouter, HTTPException, Request, WebSocket
from fastapi.responses import FileResponse

from idaes_studio.contracts import LoadExampleInput, PatchRequest
from idaes_studio.contracts import mcp_io as io
from .routes_costing import create_costing_router
from .routes_distillation import create_distillation_router
from .routes_dynamics import create_dynamics_router
from .routes_recovery import create_recovery_router
from idaes_studio.server.routes_databank import create_databank_router


def create_router(service, *, connect=True, chat=True):
    router = APIRouter()
    router.include_router(create_dynamics_router(service))
    router.include_router(create_recovery_router(service))
    router.include_router(create_costing_router(service))
    router.include_router(create_distillation_router(service))
    router.include_router(create_databank_router(service))
    router.get("/api/examples")(service.list_examples)

    @router.get("/api/examples/{example_id}/preview")
    async def example_preview(example_id: str):
        path = service.example_preview_path(example_id)
        if path is None:
            raise HTTPException(404)
        return FileResponse(
            path,
            media_type="image/svg+xml",
            headers={
                "Cache-Control": "private, no-cache",
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox",
            },
        )

    @router.post("/api/examples/load")
    async def load_example(body: LoadExampleInput):
        return await service.load_example(body)

    router.get("/api/status")(service.get_status)
    router.get("/api/model")(service.get_projection)
    router.get("/api/diagnostics")(service.get_diagnostics)
    router.get("/api/activity")(service.get_activity)
    router.get("/api/snapshots/{name}/model")(service.get_snapshot_projection)

    @router.post("/api/patch")
    async def patch(body: PatchRequest):
        return await service.apply_flowsheet_patch(body)

    router.get("/api/manifest")(service.get_manifest)

    @router.post("/api/redo")
    async def redo():
        return await service.redo()

    @router.post("/api/undo")
    async def undo():
        return await service.undo()

    @router.post("/api/inspect")
    async def inspect(body: io.InspectModelInput):
        return await service.inspect_model(body)

    @router.post("/api/diagnostics")
    async def diagnostics(body: io.RunDiagnosticsInput):
        return await service.run_diagnostics(body)

    @router.post("/api/initialize")
    async def initialize(body: io.InitializeFlowsheetInput):
        return await service.initialize_flowsheet(body)

    @router.post("/api/solve")
    async def solve(body: io.SolveFlowsheetInput):
        return await service.solve_flowsheet(body)

    @router.post("/api/cancel")
    async def cancel(body: io.CancelJobInput):
        return await service.cancel_job(body)

    @router.post("/api/snapshots")
    async def snapshots(body: io.SnapshotManageInput):
        return await service.snapshot_manage(body)

    @router.get("/api/snapshots")
    async def list_snapshots():
        return await service.snapshot_manage(action="list")

    @router.delete("/api/snapshots")
    @router.delete("/api/snapshots/{name}")
    async def delete_snapshot(name: str):
        return await service.snapshot_manage(action="delete", name=name)

    @router.post("/api/catalog")
    async def catalog(body: io.CatalogSearchInput):
        return await service.catalog_search(body)

    @router.get("/api/catalog")
    async def search(
        query: str = "",
        kind: io.CatalogKind | None = None,
        detail: io.Detail = "summary",
        limit: io.Limit = 20,
    ):
        return await service.catalog_search(
            query=query, kind=kind, detail=detail, limit=limit
        )

    @router.get("/api/files")
    async def files(path: str | None = None):
        if path is None:
            return {"files": await service.list_files()}
        return {"path": path, "content": await service.read_file(path)}

    @router.post("/api/reload")
    async def reload(body: io.ReloadWorkspaceInput = io.ReloadWorkspaceInput()):
        return await service.reload_workspace(body)

    @router.post("/api/export")
    async def export(body: io.ExportPythonInput = io.ExportPythonInput()):
        return await service.export_python(body)

    @router.post("/api/exec")
    async def execute(body: io.ExecKernelPythonInput):
        return await service.exec_kernel_python(body)

    @router.websocket("/ws")
    async def websocket(websocket: WebSocket, since: int | None = None):
        await service.hub.connect(websocket, since)

    if connect:

        @router.get("/api/connect")
        async def connection(request: Request):
            return {"url": request.app.state.server_info["mcp_url"]}

        @router.post("/api/connect")
        async def configure():
            raise HTTPException(501, "MCP client configuration is unavailable")

    if chat:

        @router.post("/api/chat/plan")
        @router.post("/api/chat/plan/preview")
        @router.post("/api/chat/build")
        @router.post("/api/chat")
        async def chat_unavailable():
            raise HTTPException(501, "Studio chat is unavailable")

    return router
