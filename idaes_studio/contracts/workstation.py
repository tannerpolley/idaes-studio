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
"""Workstation inventory and editable build proposals."""

from typing import Literal
from pydantic import Field
from .ops import Name, FlowsheetOp, PatchResult
from .kernel_msgs import Contract, JsonObject, Revision


class PhaseInfo(Contract):
    name: str
    kind: Literal["vapor", "liquid", "solid", "other"]
    eos: (
        Literal[
            "ideal",
            "peng_robinson",
            "soave_redlich_kwong",
            "cubic",
            "helmholtz",
            "other",
        ]
        | None
    ) = None


class PropertySource(Contract):
    id: str
    title: str
    fingerprint: str


class PropertyProvenance(Contract):
    engine: str
    sources: list[PropertySource]


class PropertyPackageInfo(Contract):
    name: str
    type_id: str
    components: list[str]
    phases: list[PhaseInfo]
    state_definition: str | None = None
    used_by: list[str] = []
    provenance: PropertyProvenance | None = None


class ReactionInfo(Contract):
    name: str
    kind: Literal["rate", "equilibrium", "stoichiometric"]
    stoichiometry: dict[str, float] = {}


class ReactionPackageInfo(Contract):
    name: str
    type_id: str
    property_package: str | None = None
    reactions: list[ReactionInfo] = []
    used_by: list[str] = []


class PortInfo(Contract):
    name: str
    direction: Literal["inlet", "outlet"]


class EnergyStreamInfo(Contract):
    id: str
    unit: str
    kind: Literal["heat", "work"]
    variable: str
    target: str


class UnitManifest(Contract):
    name: str
    type_id: str
    property_package: str | None = None
    reaction_package: str | None = None
    config: JsonObject = {}
    ports: list[PortInfo] = []
    energy: list[EnergyStreamInfo] = []


class StudioManifest(Contract):
    rev: Revision
    struct_hash: str
    property_packages: list[PropertyPackageInfo] = []
    reaction_packages: list[ReactionPackageInfo] = []
    units: list[UnitManifest] = []


# --- Build with AI ---
class PlanAssumption(Contract):
    key: Name
    label: str
    value: float
    units: str | None = None
    op_index: int = Field(ge=0)
    field: Literal["value", "lb", "ub"] = "value"
    note: str = ""


class PlanChange(Contract):
    kind: Literal[
        "add_equipment",
        "remove_equipment",
        "connect",
        "disconnect",
        "specify",
        "setting",
    ]
    description: str


class BuildPlan(Contract):
    plan_id: str
    request: str
    summary: str
    planner: Literal["builtin", "anthropic", "openai", "local"]
    rev: Revision
    ops: list[FlowsheetOp] = Field(min_length=1)
    assumptions: list[PlanAssumption] = []
    changes: list[PlanChange] = []
    preview: PatchResult | None = None


class PlanRequest(Contract):
    message: str = Field(min_length=1)
    provider: Literal["auto", "builtin", "anthropic", "openai", "local"] = "auto"
    model: str | None = None
    names: dict[str, str] = {}


class PlanResponse(Contract):
    plan: BuildPlan | None = None
    message: str = ""


class BuildRequest(Contract):
    plan: BuildPlan
    values: dict[str, float] = {}


Ecosystem = Literal["IDAES", "IDAES Examples", "WaterTAP", "PrOMMiS"]


class ExampleSummary(Contract):
    # sync-contracts removes every "title" key, including real properties.
    # Preserve the required field for its TypeScript compiler.
    model_config = {"json_schema_extra": {"allOf": [{"tsType": "{ title: string }"}]}}

    id: Name
    title: str
    description: str
    category: str
    ecosystem: Ecosystem
    units: int | None = None
    streams: int | None = None
    thermodynamics: list[str] = []
    solved: bool = False
    preview: bool = False
    max_residual: float | None = None
    solve_time_s: float | None = None


class ExamplesListOutput(Contract):
    examples: list[ExampleSummary]


class LoadExampleInput(Contract):
    id: Name


class LoadExampleOutput(Contract):
    id: Name
    rev: Revision
    state_seq: Revision
    solved: bool
    needs_layout: bool
    backup: str | None = None
    missing: list[str] = []
