"""SI evidence. Preserve invalid observations as JSON-safe tokens, never as zero."""

from math import isfinite
from typing import Annotated, Literal

from pydantic import BeforeValidator, Field, JsonValue
from idaes_studio.contracts.kernel_msgs import Contract, JsonObject


def _observation(value):
    if isinstance(value, bool):
        raise ValueError("Boolean is not a physical observation")
    if isinstance(value, str) and value.lower() in {
        "nan",
        "inf",
        "-inf",
        "infinity",
        "-infinity",
        "+inf",
        "+infinity",
    }:
        return str(float(value))
    if isinstance(value, float) and not isfinite(value):
        return str(value)
    return value


Observation = Annotated[
    float | Literal["nan", "inf", "-inf"] | None, BeforeValidator(_observation)
]
Identifier = Annotated[str, Field(min_length=1)]
SHA256 = Annotated[str, Field(pattern="^[0-9a-f]{64}$")]


class Stream(Contract):
    source_id: Identifier
    tag: str = ""
    mapped_port: str = ""
    role: Literal["feed", "product", "internal"]
    basis: Identifier
    temperature_K: Observation = None
    pressure_Pa: Observation = None
    vapor_fraction: Observation = None
    z: dict[str, Observation] = {}  # CAS -> overall mole fraction
    flow_mol_s: Observation = None
    flow_kg_s: Observation = None
    enthalpy_flow_W: Observation = None
    origins: dict[str, str] = {}
    calculated: bool | None = None


class Duty(Contract):
    source_id: Identifier
    kind: Literal["heat", "work"]
    value_W: Observation
    origin: str = "reported"


class Unit(Contract):
    source_id: Identifier
    tag: str = ""
    type_id: str
    mapped_id: str | None = None
    specs: JsonObject = {}


class Stage(Contract):
    position: int = Field(
        ge=1, description="One-based, including condenser and reboiler"
    )
    temperature_K: Observation
    x: dict[str, Observation] = {}
    y: dict[str, Observation] = {}
    liquid_mol_s: Observation = None
    vapor_mol_s: Observation = None


class FieldComparison(Contract):
    unit: str
    reference: Observation
    actual: Observation
    signed_delta: float | None = None
    abs_delta: float | None = None
    rel_delta: float | None = None
    limit: float | None = Field(default=None, ge=0)
    origin: str
    verdict: Literal[
        "within_target",
        "target_miss",
        "missing",
        "nonfinite",
        "unmatched_basis",
        "missing_scale",
    ]


class StreamComparison(Contract):
    reference: Stream | None
    actual: Stream | None
    fields: dict[str, FieldComparison]


class Closure(Contract):
    molar_residual_mol_s: float | None
    mass_residual_kg_s: float | None
    component_residual_mol_s: dict[str, float | None]
    energy_residual_W: float | None
    relative_molar: float | None
    relative_mass: float | None
    relative_component: dict[str, float | None]
    relative_energy: float | None
    passed: bool | None


class ParityReport(Contract):
    version: Literal[1] = 1
    reference_kind: Literal["saved", "live", "benchmark"]
    reference_engine: str
    actual_engine: str
    feeds: dict[str, StreamComparison]
    predictions: dict[str, StreamComparison]
    duties: dict[str, FieldComparison] = {}
    stages: dict[int, dict[str, FieldComparison]] = {}
    reference_closure: Closure | None = None
    actual_closure: Closure | None = None
    limit_evidence: JsonObject = {}


class UnsupportedItem(Contract):
    source_id: str
    tag: str
    location: str
    raw_value: JsonValue
    reason: Identifier
    severity: Literal["warning", "error"]


class LiveReference(Contract):
    """DWSIM worker evidence. The importer also checks IDs and digest against its input."""

    version: Literal[1] = 1
    source_sha256: SHA256
    engine_version: Identifier
    streams: list[Stream] = Field(min_length=1)
    duties: list[Duty] = []
    diagnostics: list[str] = []


class ImportReport(Contract):
    version: Literal[1] = 1
    source_sha256: SHA256
    status: Literal["rejected", "imported", "validated", "validation_failed"]
    units: list[Unit] = []
    streams: list[Stream] = []
    duties: list[Duty] = []
    connections: list[JsonObject] = []
    graphics: list[JsonObject] = []
    unsupported: list[UnsupportedItem] = []
    mappings: JsonObject = {}
    diagnostics: list[str] = []
    comparisons: list[ParityReport] = []
