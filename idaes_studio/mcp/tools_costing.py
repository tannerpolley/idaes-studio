"""Read-only economic tools, with the same input models as HTTP."""

from fastmcp.server.dependencies import get_context
from fastmcp.tools import Tool, ToolResult
from ..costing.contracts import OPERATIONS
from ..costing.facade import CostingError, CostingFacade

COSTING_TOOLS = {"costing_" + op for op in OPERATIONS if op != "save"}


def register_costing_tools(mcp, service, *, client_name):
    facade = CostingFacade(service)

    class CostingTool(Tool):
        async def run(self, arguments):
            try:
                result = await facade.call(
                    self.name.removeprefix("costing_"),
                    arguments,
                    actor=f"MCP:{client_name(get_context())}",
                )
                content = result.model_dump(mode="json")
            except CostingError as exc:
                content = exc.body
            return ToolResult(structured_content=content)

    for name in sorted(COSTING_TOOLS):
        operation = name.removeprefix("costing_")
        mcp.add_tool(
            CostingTool(
                name=name,
                parameters=OPERATIONS[operation][0].model_json_schema(),
                description=f"Costing {operation.replace('_', ' ')} on saved process specifications, without saving changes.",
            )
        )
