"""Authenticated column routes mounted inside the Studio guard."""

from fastapi import APIRouter, HTTPException
from ..distillation.contracts import (
    ColumnList,
    Profile,
    FugInput,
    FugEstimate,
    WarmStartResult,
)
from ..distillation.facade import DistillationFacade, UnknownColumn


def create_distillation_router(service):
    api = DistillationFacade(service)
    router = APIRouter(prefix="/api/distillation")

    async def call(action, *args):
        try:
            return await action(*args)
        except UnknownColumn as exc:
            raise HTTPException(404, str(exc)) from exc
        except (ValueError, ArithmeticError) as exc:
            raise HTTPException(422, str(exc)) from exc

    @router.get("/columns")
    async def columns() -> ColumnList:
        return await call(api.columns)

    @router.get("/{unit_id}/profile")
    async def profile(unit_id: str) -> Profile:
        return await call(api.profile, unit_id)

    @router.post("/{unit_id}/fug")
    async def fug(unit_id: str, body: FugInput) -> FugEstimate:
        return await call(api.fug, unit_id, body)

    @router.post("/{unit_id}/warm-start")
    async def warm(unit_id: str, body: FugInput) -> WarmStartResult:
        return await call(api.warm_start, unit_id, body)

    return router
