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
"""Structured diagnostics and cached model views for all Studio clients."""

from typing import Literal

from .kernel_msgs import Contract, JsonObject, Revision
from .ops import Mode


class DmBlock(Contract):
    variables: list[str] = []
    equations: list[str] = []


class DmPartitionSummary(Contract):
    underconstrained: list[DmBlock] = []
    overconstrained: list[DmBlock] = []
    square: list[DmBlock] = []
    well_constrained: list[DmBlock] = []


class UnitDiagnosticOverlay(Contract):
    # A single unit or arc can participate in opposing DM blocks.
    uc: list[str] = []
    oc: list[str] = []
    active_bounds: list[str] = []
    max_residual: float | None = None


class WarningItem(Contract):
    code: str
    message: str
    components: list[str] = []


class KnownBenignItem(WarningItem):
    reason: str


class UnsupportedBlockItem(Contract):
    name: str
    type_id: str
    reason: str


class SvdSummary(Contract):
    singular_values: list[float]
    near_singular: list[DmBlock] = []


class DegeneracySet(Contract):
    equations: list[str]
    multipliers: dict[str, float] = {}


class JacobianConditionSummary(Contract):
    condition_number: float | None
    scaled: bool
    singular: bool = False


class ScaledItem(Contract):
    name: str
    value: float


class ScalingSummary(Contract):
    badly_scaled_variables: list[ScaledItem] = []
    badly_scaled_constraints: list[ScaledItem] = []
    large_residuals: list[ScaledItem] = []


class PropertyCheck(Contract):
    """A solved property against an independent native calculation."""

    state: str
    quantity: str
    value: float | None
    reference: float | None
    units: str
    status: Literal["agrees", "differs", "undecided"]
    message: str | None = None


class DiagnosticsReport(Contract):
    dof: int
    dm: DmPartitionSummary | None = None
    unit_overlays: dict[str, UnitDiagnosticOverlay] = {}
    arc_overlays: dict[str, UnitDiagnosticOverlay] = {}
    warnings: list[WarningItem] = []
    known_benign: list[KnownBenignItem] = []
    unsupported: list[UnsupportedBlockItem] = []
    svd: SvdSummary | None = None
    degeneracy_sets: list[DegeneracySet] = []
    jacobian: JacobianConditionSummary | None = None
    scaling: ScalingSummary | None = None
    property_checks: list[PropertyCheck] = []


class _Component(Contract):
    unit: str | None = None
    name: str
    units: str | None = None
    origin: Literal["workspace", "code", "generated"] = "workspace"
    source: str | None = None
    scaling_factor: float | None = None
    lb: float | None = None
    ub: float | None = None


class VariableInfo(_Component):
    equations: list[str] | None = None
    value: float | None
    fixed: bool
    active_bound: Literal["lb", "ub", "both"] | None = None


class EquationInfo(_Component):
    variables: list[str] | None = None
    active: bool
    residual: float | None = None
    dual: float | None = None
    latex: str | None = None
    latex_truncated: bool = False


class StreamInfo(Contract):
    name: str
    source: str
    destination: str
    values: dict[str, float | None] = {}
    units: dict[str, str] = {}


class ModelProjection(Contract):
    rev: Revision
    state_seq: Revision
    struct_hash: str
    dof: int
    mode: Mode = "simulate"
    topology: JsonObject = {}
    variables: list[VariableInfo] = []
    equations: list[EquationInfo] = []
    streams: list[StreamInfo] = []
    diagnostics: DiagnosticsReport | None = None
    stale_while_running: bool = False
