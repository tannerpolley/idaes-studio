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
"""Closed contracts shared by the workspace, REST and read-only tools."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_serializer, model_validator

MethodId = Literal[
    "ideal",
    "peng_robinson",
    "srk",
    "nrtl",
    "uniquac",
    "iapws95",
    "helmholtz",
    "epc_saft",
]
BackendId = MethodId | Literal["coolprop", "reaktoro"]
Phase = Literal["VL", "L", "V"]
Triple = tuple[float, float, float]
CUBIC = ("peng_robinson", "srk")
# One equation of state describes both phases of these methods.
EOS = (*CUBIC, "epc_saft")
PURE = ("iapws95", "helmholtz")
GENERIC_STATES = ("FTPx", "FcTP", "FpcTP", "FPhx")
ACTIVITY_FIELDS = ("a_ij", "a_ji", "b_ij", "b_ji")
BIP_FIELDS = {
    "peng_robinson": ("kij",),
    "srk": ("kij",),
    "epc_saft": ("kij",),
    "nrtl": ("alpha", *ACTIVITY_FIELDS),
    "uniquac": ACTIVITY_FIELDS,
}


def method_states(method):
    if method in PURE:
        return ("PH", "TPx")
    return GENERIC_STATES[:2] if method == "epc_saft" else GENERIC_STATES


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class OptionalFields(Contract):
    @model_serializer(mode="wrap")
    def omit_missing(self, handler):
        return {k: v for k, v in handler(self).items() if v is not None}


class Bounds(OptionalFields):
    temperature: Triple | None = None
    pressure: Triple | None = None
    flow: Triple | None = None


class BipRecord(OptionalFields):
    pair: tuple[str, str]
    kij: float | None = None
    alpha: float | None = None
    a_ij: float | None = None
    a_ji: float | None = None
    b_ij: float | None = None
    b_ji: float | None = None

    @model_validator(mode="after")
    def orient(self):
        i, j = self.pair
        if i == j:
            raise ValueError("Choose two different compounds.")
        if i > j:
            self.pair = (j, i)
            self.a_ij, self.a_ji = self.a_ji, self.a_ij
            self.b_ij, self.b_ji = self.b_ji, self.b_ij
        return self


class PackageSpec(OptionalFields):
    version: str | None = None
    method: MethodId
    components: list[str] = Field(min_length=1)
    phases: Phase = "VL"
    state: Literal["FTPx", "FcTP", "FpcTP", "FPhx", "PH", "TPx"] | None = None
    bounds: Bounds | None = None
    bips: list[BipRecord] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_selection(self):
        from .store import HELMHOLTZ_FLUIDS

        selected = set(self.components)
        if len(selected) != len(self.components):
            raise ValueError("Choose each compound once.")
        if self.method == "iapws95" and self.components != ["water"]:
            raise ValueError("IAPWS-95 requires water alone.")
        if self.method == "helmholtz" and (
            len(selected) != 1 or not selected.issubset(HELMHOLTZ_FLUIDS)
        ):
            raise ValueError("Choose one supported pure fluid.")
        states = method_states(self.method)
        if self.state is None:
            self.state = states[0]
        elif self.state not in states:
            raise ValueError("Choose a state supported by this method.")
        allowed = BIP_FIELDS.get(self.method, ())
        seen = set()
        for record in self.bips:
            fields = record.model_dump().keys() - {"pair"}
            if (
                not fields
                or fields - set(allowed)
                or record.pair in seen
                or not selected.issuperset(record.pair)
            ):
                raise ValueError(
                    "Check interaction fields and selected compound pairs."
                )
            seen.add(record.pair)
        return self


class MethodInfo(Contract):
    id: BackendId
    label: str
    description: str
    available: bool
    selectable: bool
    reason: str | None
    phases: list[Phase]
    states: list[str]
    bip_fields: list[str]


class SourceInfo(Contract):
    id: str
    title: str
    license: str
    url: str


class Fluid(Contract):
    id: str
    name: str


class DatabankInfo(Contract):
    version: str
    families: list[str]
    methods: list[MethodInfo]
    sources: list[SourceInfo]
    helmholtz_fluids: list[Fluid]


class CompoundSummary(Fluid):
    formula: str
    cas: str
    family: str
    liquid_data: bool
    activity_data: bool
    helmholtz: bool
    epc_saft_data: bool


class PropertyValue(Contract):
    label: str
    value: float | None
    units: str
    source: str
    t_range: tuple[float, float] | None
    derived: bool


class CompoundDetail(CompoundSummary):
    aliases: list[str]
    properties: list[PropertyValue]


class CompoundPage(Contract):
    total: int
    items: list[CompoundSummary]


class ValidationIssue(Contract):
    severity: Literal["error", "warning", "info"]
    code: str
    message: str
    components: list[str]


class BipCell(Contract):
    value: float
    origin: Literal["databank", "override", "default"]


class BipRow(Contract):
    pair: tuple[str, str]
    source: str | None
    cells: dict[str, BipCell]


class Applicability(Contract):
    id: MethodId
    applicable: bool
    reason: str | None


class ValidationResult(Contract):
    ok: bool
    spec: PackageSpec
    type_id: str
    config: dict[Literal["$databank"], PackageSpec]
    issues: list[ValidationIssue]
    gas_only: list[str]
    bounds: Bounds | None
    bips: list[BipRow]
    methods: list[Applicability]


class ValidateRequest(Contract):
    spec: PackageSpec


class NamedPackage(ValidateRequest):
    name: str


class Packages(Contract):
    rev: int
    packages: list[NamedPackage]
