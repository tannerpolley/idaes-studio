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
"""Authenticated recovery endpoints on the Studio API."""

from fastapi import APIRouter, HTTPException, Query

from idaes_studio.recovery import contracts as c
from idaes_studio.recovery.facade import RecoveryFacade


def create_recovery_router(service):
    router = APIRouter(prefix="/api/recovery")
    facade = RecoveryFacade(service)

    @router.post("/run")
    async def run(body: c.RecoveryRunInput) -> c.RecoveryRunOutput:
        return await facade.run(body)

    @router.get("/jobs/{job_id}")
    async def report(job_id: str) -> c.RecoveryReport:
        result = await facade.report(job_id)
        if result is None:
            raise HTTPException(404, "Recovery report not found")
        return result

    @router.get("/jobs")
    async def jobs(limit: int = Query(20, ge=0)) -> list[c.RecoveryJobSummary]:
        return await facade.jobs(limit)

    @router.post("/advise")
    async def advise(body: c.AdviseInput) -> c.AdvisorReport:
        return await facade.advise(body.depth)

    @router.post("/remediate")
    async def remediate(body: c.RemediateInput) -> c.RemediationResult:
        return await facade.remediate(body)

    @router.post("/rollback")
    async def rollback(body: c.RollbackInput) -> c.RollbackResult:
        return await facade.rollback(body.remediation_id)

    return router
