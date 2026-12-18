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
"""Read-only property library endpoints under the application guard."""

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse

from ..databank import store, validate_package
from ..databank.contracts import (
    CompoundDetail,
    CompoundPage,
    DatabankInfo,
    NamedPackage,
    Packages,
    ValidateRequest,
    ValidationResult,
)


def create_databank_router(service):
    router = APIRouter(prefix="/api/databank")
    router.get("/info", response_model=DatabankInfo)(store.info)

    @router.get("/compounds")
    def compounds(
        q: str = "",
        family: str = "",
        limit: int = Query(50, ge=1, le=200),
        offset: int = Query(0, ge=0),
    ) -> CompoundPage:
        return store.search(q, family, limit, offset)

    @router.get("/compounds/{id}")
    def compound(id: str) -> CompoundDetail:
        detail = store.get_compound(id)
        if detail is None:
            return JSONResponse(
                {
                    "error": {
                        "code": "UNKNOWN_COMPOUND",
                        "message": "Compound not found.",
                    }
                },
                status_code=404,
            )
        return detail

    @router.get("/packages")
    async def packages() -> Packages:
        return Packages(
            rev=service.rev,
            packages=[
                NamedPackage(name=name, spec=block.config["$databank"])
                for name, block in service.document.property_packages.items()
                if "$databank" in block.config
            ],
        )

    @router.post("/validate")
    def validate(body: ValidateRequest) -> ValidationResult:
        return validate_package(body.spec)

    return router
