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
"""Sequenced workspace events for WebSocket and SSE consumers."""

from typing import Annotated, Literal

from pydantic import AwareDatetime, Field

from .diagnostics import DiagnosticsReport
from .kernel_msgs import Contract, ErrorDetail, IpoptIterationRow, JsonObject, Revision
from .ops import Mode


class _Envelope(Contract):
    seq: Revision
    rev: Revision
    state_seq: Revision
    timestamp: AwareDatetime
    actor: str


class ModelStateUpdated(_Envelope):
    type: Literal["model_state_updated"]
    dof: int
    diff_summary: JsonObject = {}


class TopologyChanged(_Envelope):
    type: Literal["topology_changed"]
    struct_hash: str


class _JobEvent(_Envelope):
    job_id: str


class SolveStarted(_JobEvent):
    type: Literal["solve_started"]
    mode: Mode


class SolveIteration(_JobEvent):
    type: Literal["solve_iteration"]
    iterations: list[IpoptIterationRow] = Field(min_length=1)


class SolveStageChanged(_JobEvent):
    type: Literal["solve_stage_changed"]
    stage: str


SolveStatus = Literal["converged", "failed", "infeasible", "cancelled", "timeout"]


class SolveFinished(_JobEvent):
    type: Literal["solve_finished"]
    status: SolveStatus
    error: ErrorDetail | None = None
    kind: Literal["solve", "initialize"] | None = None
    # These describe the flowsheet solve, never an initialization subproblem.
    termination_condition: str | None = None
    iterations: Revision | None = None
    primal_infeasibility: float | None = None
    iterate_recovered: bool = False
    # Revision the values now held were last converged at. Null: not known solved.
    results_rev: Revision | None = None


class DiagnosticsUpdated(_Envelope):
    type: Literal["diagnostics_updated"]
    report: DiagnosticsReport


class WorkspaceReloaded(_Envelope):
    type: Literal["workspace_reloaded"]
    generation: Revision
    loaded: list[str] = []
    missing: list[str] = []


class ActivityLogged(_Envelope):
    type: Literal["activity_logged"]
    message: str
    diff_summary: JsonObject = {}


class Heartbeat(_Envelope):
    type: Literal["heartbeat"]


class ResyncRequired(_Envelope):
    type: Literal["resync_required"]
    reason: str


WsEvent = Annotated[
    ModelStateUpdated
    | TopologyChanged
    | SolveStarted
    | SolveIteration
    | SolveStageChanged
    | SolveFinished
    | DiagnosticsUpdated
    | WorkspaceReloaded
    | ActivityLogged
    | Heartbeat
    | ResyncRequired,
    Field(discriminator="type"),
]
