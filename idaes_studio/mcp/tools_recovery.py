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
"""Recovery tools share the REST contracts, with synchronous runs by default."""

from fastmcp.server.dependencies import get_context
from fastmcp.tools import Tool, ToolResult
from pydantic import ValidationError

from idaes_studio.recovery import contracts as c
from idaes_studio.recovery.facade import RecoveryFacade


class _RunInput(c.RecoveryRunInput):
    wait: bool = True


def register_recovery_tools(mcp, service, *, client_name):
    facade = RecoveryFacade(service)

    def register(name, model, description, call):
        class RecoveryTool(Tool):
            async def run(self, arguments):
                from idaes_studio.server.supervisor import StudioError

                try:
                    actor = f"MCP:{client_name(get_context())}"
                    result = await call(model.model_validate(arguments), actor)
                    if result is None:
                        raise StudioError(
                            "VALIDATION_ERROR", "Recovery report not found"
                        )
                    content = result.model_dump(mode="json")
                except StudioError as exc:
                    content = {"error": exc.error.model_dump(mode="json")}
                except ValidationError as exc:
                    content = {
                        "error": {"code": "VALIDATION_ERROR", "message": str(exc)}
                    }
                return ToolResult(structured_content=content)

        mcp.add_tool(
            RecoveryTool(
                name=name, parameters=model.model_json_schema(), description=description
            )
        )

    register(
        "recovery_run",
        _RunInput,
        "Run the guided initialize, scale, solve and continuation ladder with preserved evidence.",
        facade.run,
    )
    register(
        "recovery_report",
        c.RecoveryReportInput,
        "Read a recovery job's stage trace, verification and evidence.",
        lambda r, a: facade.report(r.job_id),
    )
    register(
        "convergence_advice",
        c.AdviseInput,
        "Map diagnostics to equipment with remediation actions.",
        lambda r, a: facade.advise(r.depth, a),
    )
    register(
        "apply_remediation",
        c.RemediateInput,
        "Apply one advisor action after saving a restore point.",
        facade.remediate,
    )
    register(
        "rollback_remediation",
        c.RollbackInput,
        "Undo a remediation.",
        lambda r, a: facade.rollback(r.remediation_id, a),
    )
