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
"""Closed JSON contracts for dynamic simulation. No IDAES model imports."""

import keyword
import math
from typing import Annotated, Literal

from pydantic import ConfigDict, Field, field_validator, model_validator

from ..contracts.kernel_msgs import Contract, ErrorDetail, Revision
from ..contracts.ops import Name

Problem = ErrorDetail


class _Strict(Contract):
    model_config = ConfigDict(strict=True)


def _optional():
    return Field(default=None, exclude_if=lambda value: value is None)


def identifier(name):
    if (
        not name.isascii()
        or not name.isidentifier()
        or name.startswith("_")
        or keyword.iskeyword(name)
    ):
        raise ValueError(f"Invalid component name {name!r}")
    return name


class QuantitySpec(_Strict):
    value: float
    units: Name


Q = QuantitySpec


class TargetRef(_Strict):
    unit: Name
    variable: Name
    component: Name | None = _optional()

    @field_validator("unit")
    @classmethod
    def valid_unit(cls, value):
        return identifier(value)

    @field_validator("variable")
    @classmethod
    def public_path(cls, path):
        for part in path.split("."):
            identifier(part)
        return path

    @property
    def key(self):
        return self.unit, self.variable, self.component


class Backward(_Strict):
    method: Literal["dae.finite_difference"]
    nfe: int = Field(gt=0)
    scheme: Literal["BACKWARD"]


class Radau(_Strict):
    method: Literal["dae.collocation"]
    nfe: int = Field(gt=0)
    ncp: int = Field(ge=1, le=5)
    scheme: Literal["LAGRANGE-RADAU"]


Grid = Annotated[Backward | Radau, Field(discriminator="method")]


class Vessel(_Strict):
    unit: Name
    phase: Name
    volume: Q

    @model_validator(mode="after")
    def positive_volume(self):
        identifier(self.unit)
        if self.volume.value <= 0:
            raise ValueError("Volume must be positive")
        return self


class Step(_Strict):
    type: Literal["step"]
    target: TargetRef
    start: float
    change: Q


class Ramp(_Strict):
    type: Literal["ramp"]
    target: TargetRef
    start: float
    end: float
    change: Q


class Bounds(_Strict):
    lower: float
    upper: float
    units: Name


class Controller(_Strict):
    id: Name
    controller_type: Literal["P", "PI", "PID"]
    cv: TargetRef
    mv: TargetRef
    setpoint: Q
    gain_p: Q
    gain_i: Q | None = _optional()
    gain_d: Q | None = _optional()
    mv_bounds: Bounds | None = _optional()
    antiwindup: Literal["NONE", "BACK_CALCULATION", "CONDITIONAL_INTEGRATION"]
    gain_b: Q | None = _optional()

    @model_validator(mode="after")
    def tuning(self):
        identifier(self.id)
        integral = self.controller_type != "P"
        for name, required in (
            ("gain_i", integral),
            ("gain_d", self.controller_type == "PID"),
            ("gain_b", self.antiwindup == "BACK_CALCULATION"),
        ):
            if (getattr(self, name) is not None) != required:
                raise ValueError(
                    f"{name} is {'required' if required else 'extraneous'} for {self.id}"
                )
        if self.antiwindup != "NONE" and not (integral and self.mv_bounds):
            raise ValueError("Anti-windup requires integral action and MV bounds")
        if self.mv_bounds and self.mv_bounds.lower >= self.mv_bounds.upper:
            raise ValueError("MV lower bound must be below upper bound")
        return self


class DynamicSpec(_Strict):
    t_start: float
    initial_time: float
    t_end: float
    time_units: Literal["s", "min", "h"]
    discretization: Grid
    holdups: list[Vessel] = Field(min_length=1)
    disturbances: list[Annotated[Step | Ramp, Field(discriminator="type")]]
    controllers: list[Controller]

    @model_validator(mode="after")
    def validate_plan(self):
        if not self.initial_time == self.t_start < self.t_end:
            raise ValueError("Require initial_time == t_start < t_end")
        nfe = self.discretization.nfe
        ncp = getattr(self.discretization, "ncp", 1)
        if nfe * ncp > 2000:
            raise ValueError("At most 2000 noninitial samples")
        dt = (self.t_end - self.t_start) / nfe
        if not math.isfinite(dt) or self.t_start + dt == self.t_start:
            raise ValueError("Grid collapses at Pyomo precision")
        boundaries = [
            self.t_start,
            *(round(self.t_start + i * dt, 6) for i in range(1, nfe)),
            self.t_end,
        ]
        from pyomo.dae.utilities import radau_tau_dict

        for left, right in zip(boundaries, boundaries[1:]):
            points = [
                left,
                *(
                    round(left + (right - left) * x, 6)
                    for x in radau_tau_dict[ncp][1:-1]
                ),
                right,
            ]
            if any(a >= b for a, b in zip(points, points[1:])):
                raise ValueError("Grid collapses at Pyomo precision")
        for event in self.disturbances:
            if not self.t_start <= event.start < self.t_end:
                raise ValueError("Event start outside horizon")
            times = [event.start]
            if isinstance(event, Ramp):
                if not event.start < event.end <= self.t_end:
                    raise ValueError("Require start < end <= t_end")
                times.append(event.end)
            for t in times:
                allowed = boundaries[:-1] if t == event.start else boundaries[1:]
                nearest = min(allowed, key=lambda x: abs(x - t))
                if abs(t - nearest) > 5e-7:
                    raise ValueError(
                        f"Off-grid event at {t}, nearest usable time {nearest}"
                    )
        for label, keys in (
            ("vessel", [v.unit for v in self.holdups]),
            ("controller", [c.id for c in self.controllers]),
            (
                "input or MV writer",
                [e.target.key for e in self.disturbances]
                + [c.mv.key for c in self.controllers],
            ),
        ):
            if len(keys) != len(set(keys)):
                raise ValueError(f"Duplicate {label}")
        return self

    def check_document(self, mode, units):
        if mode != "simulate":
            raise ValueError("Dynamics requires simulate mode")
        refs = [
            *self.holdups,
            *(e.target for e in self.disturbances),
            *(x for c in self.controllers for x in (c.cv, c.mv)),
        ]
        for ref in refs:
            if ref.unit not in units:
                raise ValueError(f"Unknown dynamic unit {ref.unit!r}")


class _Revision(_Strict):
    rev: Revision
    state_seq: Revision


class Config(_Revision):
    struct_hash: str
    dynamic: DynamicSpec | None
    units: list[str]
    template_yaml: str


class Trial(_Revision):
    snapshot: Name | None = _optional()
    dynamic: DynamicSpec | None = _optional()


class RunInput(Trial):
    wait: bool = False


class StepInput(RunInput):
    step: Step


class RunKey(_Strict):
    run_id: Name


class _Source(_Revision):
    struct_hash: str
    snapshot: str | None


class SeedValue(_Strict):
    target: TargetRef
    value: float
    units: str


class Seed(_Source):
    dof: int
    units_ok: bool
    max_relative_residual: float
    values: list[SeedValue]


class Trace(_Strict):
    id: str
    label: str
    unit: str
    kind: Literal["cv", "mv", "holdup", "input"]
    controller_id: str | None
    units: str
    values: list[float]
    setpoint: float | None
    lower: float | None
    upper: float | None


class Metric(_Strict):
    controller_id: str
    peak_deviation: float
    overshoot: float
    settling_time: float | None


class Checks(_Strict):
    steady_dof: int
    plant_dof: int
    controller_dof: int
    grid_dof: int
    units_ok: bool
    bounds_ok: bool
    residuals_ok: bool
    material_ok: bool
    energy_ok: bool
    max_raw_residual: float | None
    max_relative_residual: float | None
    worst_equation: str | None
    max_material_mol_s: float | None
    max_energy_w: float | None


class Run(_Source):
    run_id: Name
    dynamic: DynamicSpec
    status: Literal["running", "converged", "failed", "timeout"]
    stage: Literal["seed", "build", "initialize", "solve", "verify", "finished"]
    seed: Seed | None
    time: list[float]
    series: list[Trace]
    metrics: list[Metric]
    checks: Checks | None
    elapsed_s: float = Field(ge=0)
    error: Problem | None

    @model_validator(mode="after")
    def aligned(self):
        if any(a >= b for a, b in zip(self.time, self.time[1:])) or any(
            len(t.values) != len(self.time) for t in self.series
        ):
            raise ValueError("Expected increasing time and aligned traces")
        return self
