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
"""Compact read-only tools. Changes use the existing revision-locked editor."""

from typing import Annotated

from pydantic import Field, WithJsonSchema

from ..databank import store, validate_package
from ..databank.contracts import PackageSpec

DATABANK_TOOLS = frozenset(
    {"databank_search", "databank_compound", "databank_validate_package"}
)


def register_databank_tools(mcp):
    @mcp.tool
    def databank_search(
        q: str = "", family: str = "", limit: Annotated[int, Field(ge=1, le=200)] = 50
    ):
        """Find compounds."""
        return store.search(q, family, limit).model_dump(mode="json")

    @mcp.tool
    def databank_compound(id: str):
        """Read properties."""
        detail = store.get_compound(id)
        if detail is None:
            raise ValueError("Compound not found.")
        return detail.model_dump(mode="json")

    @mcp.tool
    def databank_validate_package(
        spec: Annotated[PackageSpec, WithJsonSchema({"type": "object"})],
        name: str = "thermo",
    ):
        """Check method and components."""
        result = validate_package(spec).model_dump(mode="json")
        result["op"] = dict(
            op="add_property_package",
            name=name,
            type_id=result["type_id"],
            config=result["config"],
        )
        return result
