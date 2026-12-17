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
"""Preview and commit editable plans through the authenticated MCP writer."""

import json
import os
import re
from types import SimpleNamespace
from uuid import uuid4

import httpx
from fastapi import APIRouter, Request
from pydantic import BaseModel, Field, ValidationError
from idaes_studio.contracts import (
    BuildPlan,
    BuildRequest,
    FlowsheetOp,
    PatchRequest,
    PatchResult,
    PlanAssumption,
    PlanChange,
    PlanRequest,
    PlanResponse,
)
from idaes_studio.server.supervisor import StudioError
from . import providers
from .loop import _client
from .planner import plan_builtin


class _Draft(BaseModel):
    summary: str
    ops: list[FlowsheetOp] = Field(min_length=1)
    assumptions: list[PlanAssumption]
    changes: list[PlanChange]


def bind(plan, values):
    ops = [op.model_dump() for op in plan.ops]
    for a in plan.assumptions:
        if a.op_index >= len(ops) or a.field not in ops[a.op_index]:
            raise StudioError(
                "VALIDATION_ERROR", "An assumption does not match its proposed change."
            )
        ops[a.op_index][a.field] = values.get(a.key, a.value)
    try:
        return PatchRequest(
            expected_rev=plan.rev, ops=ops, note="AI build: " + plan.summary
        )
    except ValidationError as exc:
        raise StudioError(
            "VALIDATION_ERROR", "Check the proposed values and limits."
        ) from exc


async def _patch(request, plan, values, *, dry_run):
    patch = bind(plan, values)
    patch.dry_run = dry_run
    async with _client(request, plan.planner) as client:
        reply = await client.call_tool(
            "apply_flowsheet_patch", patch.model_dump(mode="json"), raise_on_error=False
        )
    result = reply.structured_content
    if not result or "error" in result:
        code = (result or {}).get("error", {}).get("code", "VALIDATION_ERROR")
        message = {
            "REV_CONFLICT": "The flowsheet changed. Please create a new plan.",
            "JOB_RUNNING": "Please wait for the current calculation to finish.",
        }.get(
            code,
            "Could not apply these changes. Check the equipment and specifications.",
        )
        if code in ("EXEC_DISABLED", "INTERNAL_ERROR"):
            code = "VALIDATION_ERROR"
        raise StudioError(code, message)
    return PatchResult.model_validate(result)


async def _propose(provider, kind, req, doc, view):
    tool = SimpleNamespace(
        name="propose_build_plan",
        description="Propose one flowsheet change. Use display names and plain engineering language in all descriptions, labels and notes.",
        input_schema=_Draft.model_json_schema(),
    )
    context = dict(
        names=req.names,
        units={
            n: dict(
                type=u.type_id,
                ports=view.topology["units"].get(n, {}).get("ports", []),
                property_package=u.config.get("property_package"),
            )
            for n, u in doc.units.items()
        },
        arcs={n: a.model_dump() for n, a in doc.arcs.items()},
        fixed=[(v.name, v.value, v.units) for v in view.variables if v.fixed],
        positions=doc.canvas.get("positions", {}),
    )
    messages = [dict(role="user", content=json.dumps(context) + "\n" + req.message)]
    async for item in provider.stream(messages, [tool]):
        if getattr(item, "name", None) == tool.name:
            draft = _Draft.model_validate(item.arguments)
            # Provider prose is visible verbatim. Reject drafts containing raw
            # equipment tags or implementation paths rather than exposing them.
            prose = [draft.summary, *(c.description for c in draft.changes)]
            for assumption in draft.assumptions:
                prose.extend((assumption.label, assumption.note))
            tags = set(doc.units) | set(doc.arcs)
            tags.update(op.name for op in draft.ops if op.op in ("add_unit", "add_arc"))
            for line in prose:
                if re.search(r"\b(?:fs|idaes)\.|\w_\w", line) or any(
                    re.search(rf"\b{re.escape(tag)}\b", line) and req.names.get(tag) != tag
                    for tag in tags
                ):
                    return None
            plan = BuildPlan(
                plan_id=uuid4().hex,
                request=req.message,
                planner=kind,
                rev=view.rev,
                **draft.model_dump(),
            )
            bind(plan, {})
            return plan


def create_router(service, *, provider_factory=None):
    router = APIRouter()

    @router.post("/api/chat/plan")
    async def make_plan(req: PlanRequest, request: Request) -> PlanResponse:
        view = await service.get_projection()
        doc = service.document
        kind = req.provider
        if kind == "auto":
            kind = next(
                (
                    k
                    for k in ("anthropic", "openai")
                    if os.getenv(k.upper() + "_API_KEY")
                ),
                "builtin",
            )
        plan = None
        message = ""
        if kind != "builtin":
            try:
                provider = (provider_factory or providers.get_provider)(kind, req.model)
                plan = await _propose(provider, kind, req, doc, view)
            except (providers.ProviderError, httpx.HTTPError, ValueError, StudioError):
                plan = None
            if plan is None:
                message = "The AI provider was unavailable; used the built-in engineering planner."
        if plan is None:
            plan = plan_builtin(req.message, doc, view, req.names)
            if isinstance(plan, str):
                return PlanResponse(message=(message + " " + plan).strip())
        plan.preview = await _patch(request, plan, {}, dry_run=True)
        return PlanResponse(plan=plan, message=message)

    @router.post("/api/chat/plan/preview")
    async def preview(body: BuildRequest, request: Request) -> PatchResult:
        return await _patch(request, body.plan, body.values, dry_run=True)

    @router.post("/api/chat/build")
    async def build(body: BuildRequest, request: Request) -> PatchResult:
        return await _patch(request, body.plan, body.values, dry_run=False)

    return router
