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
"""Dynamics tools share REST data models and await completion by default."""

from fastmcp.tools import Tool, ToolResult
from pydantic import ValidationError

from ..contracts.kernel_msgs import Contract
from ..dynamics import contracts as c
from ..dynamics.facade import dynamics_for
from ..server.supervisor import StudioError


class _RunInput(c.RunInput):
    wait: bool = True


class _StepInput(c.StepInput):
    wait: bool = True


_DYNAMICS_MODELS = {
    "dynamics_config": Contract,
    "dynamics_seed": c.Trial,
    "dynamics_run": _RunInput,
    "dynamics_step_test": _StepInput,
    "dynamics_trajectory": c.RunKey,
}


DYNAMICS_TOOLS = frozenset(_DYNAMICS_MODELS)


def register_dynamics_tools(mcp, service):
    facade = dynamics_for(service)

    def register(name, description, call):
        model = _DYNAMICS_MODELS[name]

        class DynamicsTool(Tool):
            async def run(self, arguments):
                try:
                    result = await call(model.model_validate(arguments))
                    content = result.model_dump(mode="json")
                except StudioError as exc:
                    content = {"error": exc.error.model_dump(mode="json")}
                except ValidationError as exc:
                    content = {
                        "error": c.Problem(
                            code="VALIDATION_ERROR", message=str(exc)
                        ).model_dump()
                    }
                return ToolResult(structured_content=content)

        mcp.add_tool(
            DynamicsTool(
                name=name, description=description, parameters=model.model_json_schema()
            )
        )

    register(
        "dynamics_config",
        "Read project dynamics settings and the portable tank template.",
        lambda _: facade.config(),
    )
    register(
        "dynamics_seed",
        "Check a steady operating point for a dynamic trial.",
        facade.seed,
    )
    register("dynamics_run", "Simulate a detached dynamic trial.", facade.run)
    register(
        "dynamics_step_test",
        "Run a trial with one replacement step disturbance.",
        facade.step_test,
    )
    register(
        "dynamics_trajectory",
        "Read a running or completed dynamic trajectory.",
        lambda key: facade.get_run(key.run_id),
    )
