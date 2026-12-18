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
"""Validate the UI's recovery examples against the server wire contracts."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from idaes_studio.recovery.contracts import (
    AdvisorReport,
    RecoveryReport,
    RemediationResult,
)

MODELS = {
    "advisor_report.json": AdvisorReport,
    "recovery_report_converged.json": RecoveryReport,
    "recovery_report_failed.json": RecoveryReport,
    "remediation_result.json": RemediationResult,
}


def _validate(directory):
    for name, model in MODELS.items():
        model.model_validate(json.loads((directory / name).read_text()))


@pytest.mark.unit
def test_ui_fixtures():
    _validate(
        Path(__file__).resolve().parents[3]
        / "studio-ui/src/__tests__/recovery/fixtures"
    )


@pytest.mark.unit
def test_fixture_validation(tmp_path):
    stamp = "2026-01-01T00:00:00Z"
    state = dict(rev=1, state_seq=1, struct_hash="h")
    examples = {
        "advisor_report.json": dict(
            **state, generated_at=stamp, depth="quick", dof=0, summary="Ready"
        ),
        "remediation_result.json": dict(
            remediation_id="r",
            kind="flip_spec",
            status="applied",
            checkpoint="p",
            rollback="undo",
            message="Applied",
        ),
    }
    for status in ("converged", "failed"):
        examples[f"recovery_report_{status}.json"] = dict(
            **state,
            job_id="j",
            status=status,
            plan={},
            started_at=stamp,
            stages=[],
            evidence=dict(
                job_dir="j", pre_snapshot="p", ipopt_log="log", trace="trace"
            ),
            message="Finished",
        )
    for name, data in examples.items():
        (tmp_path / name).write_text(json.dumps(data))
    _validate(tmp_path)
    (tmp_path / "remediation_result.json").write_text("{}")
    with pytest.raises(ValidationError):
        _validate(tmp_path)
