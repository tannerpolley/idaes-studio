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
"""Request and result types shared by MCP tools and the Studio service."""

from typing import Annotated, Literal

from pydantic import AwareDatetime, Field

from .diagnostics import DiagnosticsReport, ModelProjection
from .events import SolveStatus
from .kernel_msgs import Contract, ErrorDetail, JsonObject, JsonValue, Revision
from .ops import Mode, Name, PatchRequest, PatchResult

Limit = Annotated[int, Field(gt=0)]
CatalogKind = Literal["unit", "property", "reaction"]
Detail = Literal["summary", "full"]


class CatalogSearchInput(Contract):
    query: str = ""
    kind: CatalogKind | None = None
    detail: Detail = "summary"
    config: JsonObject = {}
    limit: Limit = 20


class CatalogEntry(Contract):
    type_id: str
    kind: CatalogKind
    name: str
    description: str = ""
    config: JsonObject = {}
    ports: list[str] = []
    required_properties: list[str] = []
    icon: str | None = None


class CatalogSearchOutput(Contract):
    entries: list[CatalogEntry]
    total: Revision


class InspectModelInput(Contract):
    target: str = "status"
    detail_level: Detail = "summary"
    filters: JsonObject = {}
    limit: Limit = 100
    offset: Revision = 0


class InspectModelOutput(Contract):
    projection: ModelProjection
    total: Revision
    offset: Revision = 0


class RunDiagnosticsInput(Contract):
    scope: str = "model"
    checks: list[str] = ["structural", "numerical"]
    options: JsonObject = {}


class RunDiagnosticsOutput(Contract):
    report: DiagnosticsReport
    rev: Revision
    state_seq: Revision
    stale_while_running: bool = False


class _JobInput(Contract):
    options: JsonObject = {}
    wait: bool = True
    timeout_s: float = Field(default=600, gt=0)


class InitializeFlowsheetInput(_JobInput):
    strategy: Literal[
        "auto", "hook", "sequential", "default", "legacy", "block_triangular"
    ] = "auto"
    targets: list[str] = []


class _JobOutput(Contract):
    job_id: str
    status: SolveStatus | Literal["queued", "running"]
    error: ErrorDetail | None = None


class InitializeFlowsheetOutput(_JobOutput):
    stages: list[str] = []


class SolveFlowsheetInput(_JobInput):
    mode: Mode | None = None
    pipeline: str = "auto"
    homotopy: JsonObject | None = None
    sweep: JsonObject | None = None


class ParetoPoint(Contract):
    epsilon: float
    status: SolveStatus
    objective: float | None = None
    snapshot: str | None = None
    values: dict[str, float] = {}
    error: ErrorDetail | None = None


class SolveRunRecord(Contract):
    job_id: str
    rev: Revision
    state_seq: Revision
    struct_hash: str
    actor: str
    mode: Mode
    status: SolveStatus
    started_at: AwareDatetime
    finished_at: AwareDatetime
    stages: list[str] = []
    termination_condition: str | None = None
    objective: float | None = None
    max_residual: float | None = None
    iterations: Revision | None = None
    snapshot: str | None = None
    iterate_recovered: bool = False
    pareto: list[ParetoPoint] = []
    error: ErrorDetail | None = None
    failure_fingerprint: str | None = None
    property_engines: dict[str, str] = {}


class SolveFlowsheetOutput(_JobOutput):
    run: SolveRunRecord | None = None


class CancelJobInput(Contract):
    job_id: Name


class CancelJobOutput(Contract):
    job_id: str
    cancelled: bool
    iterate_recovered: bool = False
    restored_snapshot: str | None = None


class SnapshotManageInput(Contract):
    action: Literal["save", "restore", "list", "diff", "delete"]
    name: Name | None = None
    compare_to: Name | None = None
    top_n: Limit = 20


class SnapshotMeta(Contract):
    name: str
    timestamp: AwareDatetime
    rev: Revision
    state_seq: Revision
    struct_hash: str
    actor: str
    specs: list[JsonObject] = []
    solve_summary: JsonObject | None = None


class SnapshotManageOutput(Contract):
    snapshots: list[SnapshotMeta] = []
    diff: list[JsonObject] = []
    loaded: list[str] = []
    missing: list[str] = []


class ReloadWorkspaceInput(Contract):
    preserve_values: bool = True


class ReloadWorkspaceOutput(Contract):
    generation: Revision
    rev: Revision
    state_seq: Revision
    loaded: list[str] = []
    missing: list[str] = []


class ExportPythonInput(Contract):
    path: Name = "export_flowsheet.py"
    style: Literal["script"] = "script"
    verify: bool = False


class ExportPythonOutput(Contract):
    path: str
    verified: bool | None = None
    max_relative_error: float | None = None


class ExecKernelPythonInput(Contract):
    code: Name
    commit_mode: Literal["rollback", "keep"] = "rollback"
    timeout_s: float = Field(default=60, gt=0)


class ExecKernelPythonOutput(Contract):
    stdout: str = ""
    stderr: str = ""
    result: JsonValue = None
    spec_drift: list[JsonObject] = []
    error: ErrorDetail | None = None


TOOL_MODELS = {
    "catalog_search": (CatalogSearchInput, CatalogSearchOutput),
    "apply_flowsheet_patch": (PatchRequest, PatchResult),
    "inspect_model": (InspectModelInput, InspectModelOutput),
    "run_diagnostics": (RunDiagnosticsInput, RunDiagnosticsOutput),
    "initialize_flowsheet": (InitializeFlowsheetInput, InitializeFlowsheetOutput),
    "solve_flowsheet": (SolveFlowsheetInput, SolveFlowsheetOutput),
    "cancel_job": (CancelJobInput, CancelJobOutput),
    "snapshot_manage": (SnapshotManageInput, SnapshotManageOutput),
    "reload_workspace": (ReloadWorkspaceInput, ReloadWorkspaceOutput),
    "export_python": (ExportPythonInput, ExportPythonOutput),
    "exec_kernel_python": (ExecKernelPythonInput, ExecKernelPythonOutput),
}


class ChatDelta(Contract):
    type: Literal["delta"]
    text: str


class ChatToolCall(Contract):
    type: Literal["tool_call"]
    call_id: str
    name: str
    arguments: JsonObject


class ChatToolResult(Contract):
    type: Literal["tool_result"]
    call_id: str
    result: JsonValue


class ChatError(Contract):
    type: Literal["error"]
    error: ErrorDetail


class ChatDone(Contract):
    type: Literal["done"]
    tool_calls: int = Field(ge=0, le=20)


ChatEvent = Annotated[
    ChatDelta | ChatToolCall | ChatToolResult | ChatError | ChatDone,
    Field(discriminator="type"),
]


def tool_input_schema(tool: str) -> dict:
    """Return the MCP input schema with single-use op definitions inlined."""
    schema = TOOL_MODELS[tool][0].model_json_schema()
    definitions = schema.pop("$defs", {})

    def compact(node):
        if isinstance(node, list):
            return [compact(item) for item in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            return compact(definitions[node["$ref"].split("/")[-1]])
        # oneOf + const enforces the tags without OpenAPI's discriminator map.
        result = {
            key: compact(value)
            for key, value in node.items()
            if key not in {"title", "discriminator"}
        }
        if "const" in result or "enum" in result:
            result.pop("type", None)
        if result.get("additionalProperties") == {}:
            del result["additionalProperties"]
        return result

    return compact(schema)
