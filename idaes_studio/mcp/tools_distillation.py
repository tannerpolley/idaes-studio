"""Compact MCP adapter sharing the REST workflow."""

from fastmcp.server.dependencies import get_context
from ..distillation.contracts import FugInput
from ..distillation.facade import DistillationFacade


def register_distillation(mcp, service, client_name):
    api = DistillationFacade(service)

    @mcp.tool
    async def distillation(
        unit_id: str, action: str = "profile", inputs: dict | None = None
    ):
        """Column profile, fug or warm-start."""
        if action == "profile" and not inputs:
            result = await api.profile(unit_id)
        elif action in ("fug", "warm-start"):
            body = FugInput.model_validate(inputs)
            if action == "fug":
                result = await api.fug(unit_id, body)
            else:
                name = client_name(get_context())
                actor = name if name.startswith("chat:") else f"MCP:{name}"
                result = await api.warm_start(unit_id, body, actor)
        else:
            raise ValueError("Invalid distillation action or inputs")
        return result.model_dump(mode="json")
