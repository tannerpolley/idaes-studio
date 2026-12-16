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
"""Ordered atomic edits to a Studio workspace."""

from typing import Annotated, Literal

from pydantic import Field, model_validator

from .kernel_msgs import Contract, ErrorDetail, JsonObject, Revision

Name = Annotated[str, Field(min_length=1)]
Mode = Literal["simulate", "optimize"]


class _Named(Contract):
    name: Name


class _AddBlock(_Named):
    type_id: Name
    config: JsonObject = {}


class _UpdateBlock(_Named):
    config: JsonObject


class AddPropertyPackageOp(_AddBlock):
    op: Literal["add_property_package"]


class UpdatePropertyPackageOp(_UpdateBlock):
    op: Literal["update_property_package"]


class RemovePropertyPackageOp(_Named):
    op: Literal["remove_property_package"]


class AddReactionPackageOp(_AddBlock):
    op: Literal["add_reaction_package"]


class UpdateReactionPackageOp(_UpdateBlock):
    op: Literal["update_reaction_package"]


class RemoveReactionPackageOp(_Named):
    op: Literal["remove_reaction_package"]


class AddUnitOp(_AddBlock):
    op: Literal["add_unit"]


class UpdateUnitOp(_UpdateBlock):
    op: Literal["update_unit"]


class RemoveUnitOp(_Named):
    op: Literal["remove_unit"]


class AddArcOp(_Named):
    op: Literal["add_arc"]
    source: Name
    destination: Name


class RemoveArcOp(_Named):
    op: Literal["remove_arc"]


class _Target(Contract):
    target: Name


class SetSpecOp(_Target):
    op: Literal["set_spec"]
    value: float
    units: str | None = None
    fixed: bool = True


class UnfixSpecOp(_Target):
    op: Literal["unfix_spec"]


class SetBoundsOp(_Target):
    op: Literal["set_bounds"]
    lb: float | None
    ub: float | None
    units: str | None = None

    @model_validator(mode="after")
    def check_bounds(self):
        if self.lb is not None and self.ub is not None and self.lb > self.ub:
            raise ValueError("Lower bound exceeds upper bound")
        return self


class ScaleSpecOp(_Target):
    op: Literal["scale_spec"]
    factor: float = Field(gt=0)


class RemoveSpecOp(_Target):
    op: Literal["remove_spec"]


class SetObjectiveOp(Contract):
    op: Literal["set_objective"]
    target: Name | None
    sense: Literal["minimize", "maximize"] = "minimize"


class AddDecisionOp(_Target):
    op: Literal["add_decision"]


class RemoveDecisionOp(_Target):
    op: Literal["remove_decision"]


class AddInequalityOp(_Named):
    op: Literal["add_inequality"]
    target: Name
    sense: Literal["<=", ">="]
    value: float
    units: str | None = None


class RemoveInequalityOp(_Named):
    op: Literal["remove_inequality"]


class SetModeOp(Contract):
    op: Literal["set_mode"]
    mode: Mode


class UpdateCanvasLayoutOp(Contract):
    op: Literal["update_canvas_layout"]
    layout: JsonObject


class UpdateSolverConfigOp(Contract):
    op: Literal["update_solver_config"]
    config: JsonObject


class UpdateInitConfigOp(Contract):
    op: Literal["update_init_config"]
    config: JsonObject


FlowsheetOp = Annotated[
    AddPropertyPackageOp
    | UpdatePropertyPackageOp
    | RemovePropertyPackageOp
    | AddReactionPackageOp
    | UpdateReactionPackageOp
    | RemoveReactionPackageOp
    | AddUnitOp
    | UpdateUnitOp
    | RemoveUnitOp
    | AddArcOp
    | RemoveArcOp
    | SetSpecOp
    | UnfixSpecOp
    | SetBoundsOp
    | ScaleSpecOp
    | RemoveSpecOp
    | SetObjectiveOp
    | AddDecisionOp
    | RemoveDecisionOp
    | AddInequalityOp
    | RemoveInequalityOp
    | SetModeOp
    | UpdateCanvasLayoutOp
    | UpdateSolverConfigOp
    | UpdateInitConfigOp,
    Field(discriminator="op"),
]


class PatchRequest(Contract):
    expected_rev: Revision
    ops: list[FlowsheetOp] = Field(min_length=1)
    dry_run: bool = False
    note: str | None = None


class PatchResult(Contract):
    ok: bool
    rev: Revision
    state_seq: Revision
    struct_hash: str
    dry_run: bool
    dof_before: int | None = None
    dof_after: int | None = None
    warnings: list[str] = []
    diff_summary: JsonObject = {}
    errors: list[ErrorDetail] = []
