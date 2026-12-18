"""Authenticated costing endpoints with one error shape for both transports."""

from fastapi import APIRouter
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from ..costing.contracts import OPERATIONS
from ..costing.facade import CostingError, CostingFacade, validation_error


class CostingRoute(APIRoute):
    def get_route_handler(self):
        call = super().get_route_handler()

        async def handle(request):
            try:
                return await call(request)
            except RequestValidationError as exc:
                error = validation_error(exc)
            except CostingError as exc:
                error = exc
            return JSONResponse(error.body, status_code=error.status)

        return handle


def create_costing_router(service):
    router = APIRouter(prefix="/api/costing", route_class=CostingRoute)
    facade = CostingFacade(service)

    @router.get("/packages", response_model=OPERATIONS["packages"][1])
    async def packages():
        return await facade.call("packages", {})

    def register(operation, request, response):
        async def endpoint(body: request):
            return await facade.call(operation, body)

        router.post(
            "/" + operation.replace("_", "-"),
            response_model=response,
            name="costing_" + operation,
        )(endpoint)

    for name, models in OPERATIONS.items():
        if name != "packages":
            register(name, *models)
    return router
