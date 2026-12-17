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
"""Public wire types and the combined JSON Schema for Studio clients."""

from pydantic import TypeAdapter

from .diagnostics import DiagnosticsReport, ModelProjection
from .events import WsEvent
from .kernel_msgs import (
    ErrorDetail,
    JobProgress,
    KernelEvent,
    KernelMessage,
    KernelRequest,
    KernelResponse,
    WorkerHello,
)
from .mcp_io import ChatEvent, TOOL_MODELS, tool_input_schema
from .ops import FlowsheetOp, PatchRequest, PatchResult

from .workstation import (
    PhaseInfo,
    PropertyPackageInfo,
    ReactionInfo,
    ReactionPackageInfo,
    PortInfo,
    EnergyStreamInfo,
    UnitManifest,
    Ecosystem,
    ExampleSummary,
    ExamplesListOutput,
    LoadExampleInput,
    LoadExampleOutput,
    StudioManifest,
    PlanAssumption,
    PlanChange,
    BuildPlan,
    PlanRequest,
    PlanResponse,
    BuildRequest,
)

__all__ = [
    "PhaseInfo",
    "PropertyPackageInfo",
    "ReactionInfo",
    "ReactionPackageInfo",
    "PortInfo",
    "EnergyStreamInfo",
    "UnitManifest",
    "Ecosystem",
    "ExampleSummary",
    "ExamplesListOutput",
    "LoadExampleInput",
    "LoadExampleOutput",
    "StudioManifest",
    "PlanAssumption",
    "PlanChange",
    "BuildPlan",
    "PlanRequest",
    "PlanResponse",
    "BuildRequest",
    "ChatEvent",
    "DiagnosticsReport",
    "ErrorDetail",
    "FlowsheetOp",
    "JobProgress",
    "KernelEvent",
    "KernelMessage",
    "KernelRequest",
    "KernelResponse",
    "ModelProjection",
    "PatchRequest",
    "PatchResult",
    "TOOL_MODELS",
    "WorkerHello",
    "WsEvent",
    "export_schema",
    "tool_input_schema",
]


def export_schema() -> dict:
    """Generate one draft 2020-12 schema with shared, locally resolvable $defs."""
    roots = {
        "ExampleSummary": ExampleSummary,
        "ExamplesListOutput": ExamplesListOutput,
        "LoadExampleInput": LoadExampleInput,
        "LoadExampleOutput": LoadExampleOutput,
        "PhaseInfo": PhaseInfo,
        "PropertyPackageInfo": PropertyPackageInfo,
        "ReactionInfo": ReactionInfo,
        "ReactionPackageInfo": ReactionPackageInfo,
        "PortInfo": PortInfo,
        "EnergyStreamInfo": EnergyStreamInfo,
        "UnitManifest": UnitManifest,
        "StudioManifest": StudioManifest,
        "PlanAssumption": PlanAssumption,
        "PlanChange": PlanChange,
        "BuildPlan": BuildPlan,
        "PlanRequest": PlanRequest,
        "PlanResponse": PlanResponse,
        "BuildRequest": BuildRequest,
        "FlowsheetOp": FlowsheetOp,
        "WsEvent": WsEvent,
        "KernelMessage": KernelMessage,
        "ChatEvent": ChatEvent,
    }
    for request, response in TOOL_MODELS.values():
        roots[request.__name__] = request
        roots[response.__name__] = response
    schemas, bundle = TypeAdapter.json_schemas(
        [(name, "validation", TypeAdapter(model)) for name, model in roots.items()],
        title="IDAES Studio contracts",
    )
    bundle["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    for (name, _), schema in schemas.items():
        # Pydantic names models but leaves top-level unions anonymous.
        bundle["$defs"].setdefault(name, schema)
    bundle["anyOf"] = [{"$ref": f"#/$defs/{name}"} for name in roots]
    return bundle
