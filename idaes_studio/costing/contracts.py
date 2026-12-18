"""Shared wire contract for the editor and MCP clients."""

from typing import Annotated, Literal
from pydantic import Field, StrictFloat, StrictInt, model_validator
from ..contracts.kernel_msgs import Contract
from .schema import CostingSpec, Kwarg, PackageId, Provenance, UtilityKind, Text

Kpi = Literal[
    "total_capex", "annual_opex", "annualized_capex", "levelized_cost", "npv", "irr"
]


class Empty(Contract):
    pass


class Save(Contract):
    expected_rev: StrictInt
    costing: CostingSpec | None


class Run(Contract):
    expected_rev: StrictInt
    costing: CostingSpec | None = None

    @model_validator(mode="after")
    def draft_or_saved(self):
        if "costing" in self.model_fields_set and self.costing is None:
            raise ValueError("Omit costing to use saved assumptions")
        return self


class Stamp(Contract):
    rev: int
    state_seq: int


class Saved(Stamp):
    costing: CostingSpec | None


class Arg(Contract):
    name: str
    label: str
    kind: Literal[
        "enum", "boolean", "number", "integer", "target", "quantity", "strings"
    ]
    required: bool
    choices: list[str]
    default: Kwarg | None


class Method(Contract):
    id: str
    label: str
    unit_ids: list[str]
    kwargs: list[Arg]


class Package(Contract):
    id: PackageId
    available: bool
    version: str | None
    reason: str | None
    base_year: int | None
    methods: list[Method]


class Target(Contract):
    target: str
    label: str
    unit_id: str | None
    units: str
    fixed: bool
    value: float | None
    can_sweep: bool


class Index(Contract):
    year: int
    cepci: float


class Packages(Saved):
    indices: list[Index]
    packages: list[Package]
    targets: list[Target]


class Amount(Contract):
    value: float | None
    units: str
    provenance: list[Provenance]
    reason: str | None

    @model_validator(mode="after")
    def explained(self):
        if self.value is None and not self.reason:
            raise ValueError("Missing value requires reason")
        return self


class Diagnostic(Contract):
    stage: str
    code: str
    message: str
    worst_equation: str | None = None
    max_scaled_residual: float | None = None
    bound_violations: int | None = None


class Equipment(Contract):
    unit_id: str | None
    label: str
    method: str
    basis: Literal["purchased", "installed", "bare_erected", "plant_addition"]
    native: Amount
    purchased: Amount
    installed: Amount


class Expense(Contract):
    id: str
    label: str
    kind: UtilityKind | Literal["fixed_om", "package_fixed", "package_variable"]
    annual_quantity: Amount
    annual_cost: Amount


class CashFlow(Contract):
    year: int
    cash: Amount


class Evaluation(Stamp):
    costing: CostingSpec
    status: Literal["ok", "failed"]
    diagnostics: list[Diagnostic]
    warnings: list[str]
    kpis: dict[Kpi, Amount]
    production: Amount
    working_capital: Amount
    equipment: list[Equipment]
    expenses: list[Expense]
    cash_flows: list[CashFlow]


class Driver(Contract):
    kind: Literal["assumption", "spec"]
    path: Text


class StudyRun(Run):
    metric: Kpi


class Sweep(StudyRun):
    driver: Driver
    values: list[StrictFloat] = Field(min_length=1)


class Factor(Contract):
    driver: Driver
    low: StrictFloat
    high: StrictFloat


class TornadoRun(StudyRun):
    factors: list[Factor] = Field(min_length=1)


class Uniform(Contract):
    kind: Literal["uniform"]
    low: StrictFloat
    high: StrictFloat

    @model_validator(mode="after")
    def interval(self):
        if self.low >= self.high:
            raise ValueError("Require low < high")
        return self


class Triangular(Uniform):
    kind: Literal["triangular"]
    mode: StrictFloat

    @model_validator(mode="after")
    def peak(self):
        if not self.low <= self.mode <= self.high:
            raise ValueError("Require low <= mode <= high")
        return self


class Normal(Contract):
    kind: Literal["normal"]
    mean: StrictFloat
    std: StrictFloat = Field(gt=0)


Dist = Annotated[Uniform | Triangular | Normal, Field(discriminator="kind")]


class Input(Contract):
    driver: Driver
    distribution: Dist


class MonteCarloRun(StudyRun):
    seed: StrictInt = Field(ge=0)
    samples: StrictInt = Field(gt=0)
    bins: StrictInt = Field(gt=0)
    inputs: list[Input] = Field(min_length=1)


class Point(Contract):
    index: int
    values: list[float]
    status: Literal["ok", "failed", "undefined", "not_run"]
    result: Amount
    diagnostic: Diagnostic | None


class Counts(Contract):
    requested: int
    ok: int
    failed: int
    undefined: int
    not_run: int


class Study(Stamp):
    metric: Kpi
    mode: Literal["algebraic", "resolve"]
    drivers: list[Driver]
    base_values: list[float]
    base: Evaluation
    counts: Counts
    points: list[Point]


Sensitivity = Study


class Row(Contract):
    driver_index: int
    low_index: int
    high_index: int
    swing: float | None


class Tornado(Study):
    rows: list[Row]


class Stats(Contract):
    p10: float
    p50: float
    p90: float
    mean: float
    std: float


class Bin(Contract):
    left: float
    right: float
    count: int


class MonteCarlo(Study):
    seed: int
    stats: Stats | None
    histogram: list[Bin]


OPERATIONS = {
    "packages": (Empty, Packages),
    "evaluate": (Run, Evaluation),
    "sensitivity": (Sweep, Sensitivity),
    "tornado": (TornadoRun, Tornado),
    "monte_carlo": (MonteCarloRun, MonteCarlo),
    "save": (Save, Saved),
}
