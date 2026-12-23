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
"""Resolve diagnostic component names against the published topology."""

import re


def owner_of(name, topology) -> tuple[str | None, str | None]:
    key = name.removeprefix("fs.").split(".", 1)[0]
    if key.endswith("_expanded") and key[:-9] in topology.get("arcs", {}):
        return None, key[:-9]
    return (key, None) if key in topology.get("units", {}) else (None, None)


def unit_label(unit_id, type_id):
    if unit_id is None:
        return "Flowsheet"
    cls = re.split(r"[:.]", type_id or "Unit")[-1]
    label = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", cls)
    if unit_id.casefold() == label.casefold():
        return label
    return f"{label} {unit_id}"
