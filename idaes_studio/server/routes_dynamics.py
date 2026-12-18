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
"""Dynamics endpoints protected by the application StudioGuard."""

from contextlib import asynccontextmanager

from fastapi import APIRouter


def create_dynamics_router(service):
    from ..dynamics.facade import dynamics_for

    facade = dynamics_for(service)

    @asynccontextmanager
    async def lifespan(app):
        try:
            yield
        finally:
            await facade.close()

    router = APIRouter(prefix="/api/dynamics", lifespan=lifespan)
    router.get("/config")(facade.config)
    router.post("/seed")(facade.seed)
    router.post("/run")(facade.run)
    router.post("/step-test")(facade.step_test)
    router.get("/runs/{run_id}")(facade.get_run)
    return router
