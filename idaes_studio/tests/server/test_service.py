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
"""Service-level open, patch, undo/redo, and reopen disclosure for invalid fixed inputs."""

import asyncio

import pytest

pytest.importorskip("fastapi")

from idaes_studio.limits import FIXED_OUT_OF_BOUNDS_CODE
from idaes_studio.server import StudioService
from idaes_studio.workspace import (
    FlowsheetDocument,
    init_project,
    save_flowsheet_atomic,
)

HOOKS = """import pyomo.environ as pyo
def post_build(m):
    m.fs.p1 = pyo.Var(initialize=50, bounds=(29, 100), units=pyo.units.kPa)
    m.fs.p2 = pyo.Var(initialize=50, bounds=(29, 100), units=pyo.units.kPa)
    m.fs.z = pyo.Var(initialize=100, units=pyo.units.kPa)
def custom_constraints(m):
    m.fs.balance = pyo.Constraint(expr=m.fs.z == m.fs.p1 + m.fs.p2)
"""


def _oob_messages(projection):
    return [
        w.message
        for w in projection.diagnostics.warnings
        if w.code == FIXED_OUT_OF_BOUNDS_CODE
    ]


@pytest.mark.component
def test_invalid_fixed_inputs_disclosed_across_open_patch_undo_redo_and_reopen(
    studio_project_dir,
):
    init_project(studio_project_dir)
    (studio_project_dir / "hooks.py").write_text(HOOKS)
    save_flowsheet_atomic(
        studio_project_dir,
        FlowsheetDocument(
            specs=[
                dict(target="p1", value=150),
                dict(target="p2", value=-5),
            ]
        ),
    )
    w_p1 = "fs.p1 is fixed at 150 kPa, above its upper limit of 100 kPa."
    w_p2 = "fs.p2 is fixed at -5 kPa, below its lower limit of 29 kPa."

    async def exercise():
        service = StudioService(studio_project_dir, enable_watcher=False)
        await service.start()
        try:
            # 1. Project open discloses both invalid fixed inputs immediately.
            proj = await service.get_projection()
            assert set(_oob_messages(proj)) == {w_p1, w_p2}

            # 2. Dry-run preview leaves flowsheet.yaml and live projection intact.
            yaml_before = (studio_project_dir / "flowsheet.yaml").read_text()
            preview = await service.apply_flowsheet_patch(
                expected_rev=service.rev,
                ops=[dict(op="set_spec", target="p1", value=60)],
                dry_run=True,
            )
            assert preview.ok and preview.warnings == [w_p2]
            assert (studio_project_dir / "flowsheet.yaml").read_text() == yaml_before
            assert set(_oob_messages(await service.get_projection())) == {w_p1, w_p2}

            # 3. Partial fix leaves 1 violation in both PatchResult and projection.
            partial = await service.apply_flowsheet_patch(
                expected_rev=service.rev,
                ops=[dict(op="set_spec", target="p1", value=60)],
            )
            assert partial.ok and partial.warnings == [w_p2]
            assert _oob_messages(await service.get_projection()) == [w_p2]

            # 4. Full fix leaves 0 violations.
            fixed = await service.apply_flowsheet_patch(
                expected_rev=service.rev,
                ops=[dict(op="set_spec", target="p2", value=40)],
            )
            assert fixed.ok and fixed.warnings == []
            assert _oob_messages(await service.get_projection()) == []

            # 5. Undo restores 1 violation in both PatchResult and projection.
            undone = await service.undo()
            assert undone.ok and undone.warnings == [w_p2]
            assert _oob_messages(await service.get_projection()) == [w_p2]

            # 6. Redo clears violations in both PatchResult and projection.
            redone = await service.redo()
            assert redone.ok and redone.warnings == []
            assert _oob_messages(await service.get_projection()) == []
        finally:
            await service.close()

        # 7. Fresh reopen with duplicate set_spec history in flowsheet.yaml
        #    (earlier invalid entries overridden by later valid entries) -> 0 warnings.
        reopened = StudioService(studio_project_dir, enable_watcher=False)
        await reopened.start()
        try:
            assert len(reopened.document.specs) == 4
            proj = await reopened.get_projection()
            assert _oob_messages(proj) == []
        finally:
            await reopened.close()

    asyncio.run(exercise())
