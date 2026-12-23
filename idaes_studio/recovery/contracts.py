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
"""Server-safe contracts for guided recovery and convergence advice."""

from typing import Annotated, Literal

from pydantic import AwareDatetime, Field

from ..contracts.events import SolveStatus
from ..contracts.kernel_msgs import Contract, ErrorDetail, JsonObject, Revision
from ..contracts.mcp_io import SolveRunRecord
from ..contracts.ops import PatchResult

PlanStage = Literal["tear_warm_start", "unit_initialize", "scale", "solve", "homotopy"]
StageId = Literal["precheck", PlanStage, "verify"]
StageStatus = Literal["pending", "running", "ok", "skipped", "failed", "not_run"]


class HomotopySpec(Contract):
    variables: list[str]
    targets: list[float]
    anchors: list[float] | None = None


class RecoveryPlan(Contract):
    stages: list[PlanStage] = [
        "tear_warm_start",
        "unit_initialize",
        "scale",
        "solve",
        "homotopy",
    ]
    units: list[str] = []  # unit_ids; [] = whole flowsheet
    use_hooks: bool = True
    tol: float = Field(1e-8, gt=0, le=1e-4)
    max_iter: int = Field(300, gt=0)
    homotopy: HomotopySpec | None = None
    tear_method: Literal["Wegstein", "Direct"] = "Wegstein"
    tear_iter_lim: int = 40
    tear_tol: float = 1e-5
    jacobian_size_limit: int = 20000
    remediation_id: str | None = None


class TearSummary(Contract):
    tear_arcs: list[str] = []
    order: list[list[str]] = []
    iterations: int | None = None
    final_error: float | None = None
    converged: bool
    method: str
    guess_source: Literal["feed", "current", "default"] | None = None


class UnitInitResult(Contract):
    unit_id: str
    method: Literal[
        "hook",
        "default_initializer",
        "legacy_initialize",
        "domain_reset_initialize",
        "feed_seeded",
        "transfer_propagated",
        "block_triangularization",
        "none",
    ]
    status: Literal["ok", "failed"]
    message: str | None = None


class SkipItem(Contract):
    unit_id: str
    reason_code: Literal[
        "vapor_only_phase_equilibrium", "scaler_error", "legacy_present"
    ]
    message: str


class HazardItem(Contract):
    code: Literal[
        "vapor_only_phase_equilibrium",
        "mixed_inequality_jacobian",
        "tiny_reference_value",
        "condition_worsened",
        "jacobian_unavailable",
    ]
    message: str
    unit_id: str | None = None
    count: int = 1


class ScalingTelemetry(Contract):
    mechanism: Literal["custom_scaler", "legacy_present", "auto_only"]
    units_scaled: list[str] = []
    units_skipped: list[SkipItem] = []
    hazards: list[HazardItem] = []
    variables_scaled: int = 0
    constraints_scaled: int = 0
    condition_before: float | None = None
    condition_after: float | None = None
    reverted: bool = False


class SolveTelemetry(Contract):
    status: SolveStatus
    termination: str | None = None
    iterations: int | None = None
    restoration_entered: bool = False
    restoration_iterations: int = 0
    final_inf_pr: float | None = None
    final_inf_du: float | None = None
    max_scaled_residual: float | None = None
    max_unscaled_residual: float | None = None
    max_relative_residual: float | None = None
    worst_equation: str | None = None
    active_bounds: int = 0
    ipopt_options: JsonObject = {}
    iterate_recovered: bool = False


class HomotopyVar(Contract):
    name: str
    anchor: float
    target: float
    units: str | None = None


class HomotopyTelemetry(Contract):
    anchor_source: (
        Literal["user", "last_converged_snapshot", "recycle_split", "reaction_extent"]
        | None
    ) = None
    candidates_tried: list[str] = []
    variables: list[HomotopyVar] = []
    anchor_converged: bool = False
    progress: float = 0.0
    steps: int = 0
    termination: str | None = None


class StageRecord(Contract):
    id: StageId
    status: StageStatus
    summary: str  # plain-language, no identifiers
    started_at: AwareDatetime | None = None
    finished_at: AwareDatetime | None = None
    wall_s: float | None = None
    checkpoint: str | None = None
    log_range: tuple[int, int] | None = None
    tear: TearSummary | None = None
    units: list[UnitInitResult] = []
    scaling: ScalingTelemetry | None = None
    solve: SolveTelemetry | None = None
    homotopy: HomotopyTelemetry | None = None


class Verification(Contract):
    tol: float
    passed: bool
    max_scaled_residual: float | None
    max_unscaled_residual: float | None
    max_relative_residual: float | None
    worst_equation: str | None = None
    bound_violations: int = 0
    tight_tol_max_rel_change: float | None = None


class EvidenceIndex(Contract):
    job_dir: str  # project-relative
    pre_snapshot: str
    failed_snapshot: str | None = None
    stage_checkpoints: list[str] = []
    ipopt_log: str
    trace: str
    failed_iterate: str | None = None
    diagnostics: str | None = None


class RecoveryReport(Contract):
    job_id: str
    plan: RecoveryPlan
    status: SolveStatus
    rev: Revision
    state_seq: Revision
    struct_hash: str
    started_at: AwareDatetime
    finished_at: AwareDatetime | None = None
    stages: list[StageRecord]
    verification: Verification | None = None
    continuation_dependent: bool = False
    evidence: EvidenceIndex
    message: str


Severity = Literal["critical", "warning", "info"]
IssueKind = Literal[
    "fixed_out_of_bounds",
    "dof_over",
    "dof_under",
    "structural_singular",
    "near_singular",
    "degenerate_equations",
    "badly_scaled_variable",
    "badly_scaled_equation",
    "at_bound",
    "large_residual",
    "initialization_failed",
    "solver_failure",
    "known_benign",
]
ActionKind = Literal[
    "rescale_unit", "rescale_flowsheet", "relax_bound", "reinitialize_unit", "flip_spec"
]


class EvidenceMetric(Contract):
    label: str
    value: float | None = None
    display: str
    threshold: str | None = None


class TechnicalRef(Contract):
    kind: Literal["variable", "equation"]
    name: str  # full Pyomo name (UI hides by default)


class RescaleUnitParams(Contract):
    kind: Literal["rescale_unit"]
    unit_id: str


class RescaleFlowsheetParams(Contract):
    kind: Literal["rescale_flowsheet"]


class ReinitializeUnitParams(Contract):
    kind: Literal["reinitialize_unit"]
    unit_id: str


class RelaxBoundParams(Contract):
    kind: Literal["relax_bound"]
    target: str  # workspace-relative ("H101.…", no "fs.")
    side: Literal["lb", "ub"]
    current: float
    proposed: float
    units: str | None = None


class FlipSpecParams(Contract):
    kind: Literal["flip_spec"]
    unfix_target: str | None = None
    fix_target: str | None = None
    fix_value: float | None = None
    units: str | None = None


ActionParams = Annotated[
    RescaleUnitParams
    | RescaleFlowsheetParams
    | ReinitializeUnitParams
    | RelaxBoundParams
    | FlipSpecParams,
    Field(discriminator="kind"),
]


class RemediationAction(Contract):
    action_id: str  # sha1(kind+params+rev+state_seq)[:12]
    kind: ActionKind
    title: str
    description: str
    params: ActionParams
    risk: Literal["safe", "changes_specs"]
    requires_confirmation: bool
    rollback: Literal["undo", "snapshot"]


class AdvisorIssue(Contract):
    issue_id: str
    kind: IssueKind
    severity: Severity
    unit_id: str | None = None
    unit_type_id: str | None = None
    arc_id: str | None = None
    related_unit_ids: list[str] = []
    equipment_label: str  # "Heater H101" | "Flowsheet"
    title: str
    explanation: str
    evidence: list[EvidenceMetric] = []
    refs: list[TechnicalRef] = []
    actions: list[RemediationAction] = []


class AdvisorReport(Contract):
    rev: Revision
    state_seq: Revision
    struct_hash: str
    generated_at: AwareDatetime
    depth: Literal["quick", "full"]
    stale_while_running: bool = False
    dof: int
    condition_number: float | None = None
    summary: str
    issues: list[AdvisorIssue] = []  # sorted: severity, then equipment_label
    flowsheet_actions: list[RemediationAction] = []
    checks_run: list[str] = []
    checks_failed: list[str] = []  # plain-language check names
    latest_recovery_job: str | None = None


class RecoveryRunInput(Contract):
    plan: RecoveryPlan = Field(default_factory=RecoveryPlan)
    wait: bool = False
    timeout_s: float = 1800


class RecoveryRunOutput(Contract):
    job_id: str
    status: SolveStatus | Literal["queued", "running"]
    run: SolveRunRecord | None = None
    report: RecoveryReport | None = None
    error: ErrorDetail | None = None


class RecoveryReportInput(Contract):
    job_id: str


class RecoveryJobSummary(Contract):
    job_id: str
    status: SolveStatus
    started_at: AwareDatetime
    failed_stage: StageId | None = None
    pre_snapshot: str
    failed_snapshot: str | None = None


class AdviseInput(Contract):
    depth: Literal["quick", "full"] = "quick"


class RemediateInput(Contract):
    action: RemediationAction
    expected_rev: Revision
    expected_state_seq: Revision
    then_solve: bool = True


class RemediationResult(Contract):
    remediation_id: str
    kind: ActionKind
    status: Literal["applied", "failed", "rejected"]
    checkpoint: str
    rollback: Literal["undo", "snapshot"]
    patch: PatchResult | None = None
    run: RecoveryRunOutput | None = None
    message: str


class RollbackInput(Contract):
    remediation_id: str


class RollbackResult(Contract):
    remediation_id: str
    method: Literal["undo", "snapshot"]
    status: Literal["rolled_back", "rejected"]
    message: str
