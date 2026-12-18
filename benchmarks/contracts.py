"""One versioned JSON object per line on stdin/stdout. Worker logs go to stderr."""

from typing import Annotated, Literal, get_args
from pydantic import Field, model_validator

from idaes_studio.contracts.kernel_msgs import Contract, JsonObject
from idaes_studio.parity.contracts import (
    SHA256,
    Closure,
    Duty,
    Identifier,
    ParityReport,
    Stage,
    Stream,
)

Engine = Literal["studio", "dwsim", "neqsim", "biosteam", "openmodelica"]
CaseId = Literal["flash", "loop", "column", "mixer-flash"]
EngineStatus = Literal["unavailable", "unsupported", "failed", "timed_out", "solved"]
Operation = Literal["probe", "prepare", "solve", "close"]
ENGINES = get_args(Engine)
CASE_IDS = get_args(CaseId)
Nanoseconds = Annotated[int, Field(strict=True, gt=0)]


class Case(Contract):
    id: CaseId
    components: dict[str, str]  # CAS -> name
    thermo: Literal["ideal", "peng_robinson"]
    kij: float | None = None
    feeds: list[Stream] = Field(min_length=1)
    specs: JsonObject
    checks: JsonObject
    fixture: str | None = None


class Optimization(Contract):
    capability: Literal["native", "external", "unsupported", "unknown"]
    evidence: Identifier
    tested: bool


class Request(Contract):
    version: Literal[1] = 1
    op: Operation
    case: Case | None = None
    force: bool = False

    @model_validator(mode="after")
    def payload(self):
        if (self.op == "prepare") != (self.case is not None):
            raise ValueError("Only prepare requires a case")
        if self.force and self.op != "solve":
            raise ValueError("Only solve can force a reset and recalculation")
        return self


class Reply(Contract):
    version: Literal[1] = 1
    op: Operation
    status: EngineStatus | Literal["ok"]
    reason: str = ""
    engine_version: str | None = None
    capabilities: JsonObject = {}
    optimization: Optimization | None = None
    basis: JsonObject = {}
    spec_echo: JsonObject = {}
    streams: list[Stream] = []
    duties: list[Duty] = []  # heat and shaft work, signed into the process
    stages: list[Stage] = []
    residuals: JsonObject = {}
    elapsed_ns: Nanoseconds | None = None
    recalculated: bool | None = None
    diagnostics: list[str] = []

    @model_validator(mode="after")
    def outcome(self):
        if self.status == "solved":
            if self.op != "solve" or not self.streams or self.elapsed_ns is None:
                raise ValueError("Solved requires solve results and elapsed_ns")
        elif self.status == "ok":
            if self.op == "solve":
                raise ValueError("Successful solve status must be solved")
            if self.op == "probe" and not (self.engine_version and self.optimization):
                raise ValueError("Probe requires version and optimization evidence")
            if self.op == "prepare" and not (self.basis and self.spec_echo):
                raise ValueError("Prepare requires effective basis and spec echo")
        elif not self.reason.strip():
            raise ValueError("Unsuccessful replies require a reason")
        return self


class Timing(Contract):
    cold_ns: Nanoseconds
    solve_ns: Nanoseconds
    warmups: Literal[1] = 1
    forced_ns: tuple[Nanoseconds, Nanoseconds, Nanoseconds]
    median_ns: Nanoseconds | None = None
    range_ns: tuple[Nanoseconds, Nanoseconds] | None = None

    @model_validator(mode="after")
    def summary(self):
        low, median, high = sorted(self.forced_ns)
        if self.median_ns not in (None, median) or self.range_ns not in (
            None,
            (low, high),
        ):
            raise ValueError("Timing summary disagrees with forced samples")
        self.median_ns, self.range_ns = median, (low, high)
        return self


class Manifest(Contract):
    git_revision: Identifier
    input_hashes: dict[str, SHA256]
    cpu: Identifier
    threads: JsonObject
    interpreters: JsonObject
    java: str | None
    sdk: str | None
    native_dependencies: JsonObject
    engine_versions: dict[Engine, str | None]
    solver_settings: JsonObject
    logs: list[str]


class Cell(Contract):
    case: CaseId
    engine: Engine
    status: EngineStatus
    reason: str = ""
    probe: Reply | None = None
    prepare: Reply | None = None
    solve: Reply | None = None
    timing: Timing | None = None
    closure: Closure | None = None
    parity: ParityReport | None = None
    checks: JsonObject = {}
    logs: list[str] = []

    @model_validator(mode="after")
    def evidence(self):
        for op in ("probe", "prepare", "solve"):
            reply = getattr(self, op)
            if reply and reply.op != op:
                raise ValueError(f"Expected {op} evidence")
        if self.status == "solved":
            if not self.solve or self.solve.status != "solved":
                raise ValueError("Solved cell requires solved evidence")
        elif not self.reason.strip():
            raise ValueError("Unsuccessful cell requires a reason")
        return self


class BenchmarkRun(Contract):
    version: Literal[1] = 1
    manifest: Manifest
    cases: list[CaseId] = list(CASE_IDS)
    engines: list[Engine] = list(ENGINES)
    cells: list[Cell]

    @model_validator(mode="after")
    def matrix(self):
        expected = {(case, engine) for case in self.cases for engine in self.engines}
        if (
            not expected
            or len(expected) != len(self.cases) * len(self.engines)
            or len(self.cells) != len(expected)
            or {(c.case, c.engine) for c in self.cells} != expected
        ):
            raise ValueError("Require one cell per selected case and engine")
        return self
