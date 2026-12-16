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
"""Full numerical rollback and value-only transfer across model rebuilds."""

import gzip
import json
import math
from pathlib import Path

from pyomo.environ import Suffix, Var

from idaes.core.util.model_serializer import from_json, to_json


def capture_checkpoint(m, path=None):
    """Keep a flat VarData index in the serializer's user metadata for migration."""
    variables = {
        v.name: {
            "value": v.value,
            "index": repr(v.index()),
            "units": str(v.get_units()),
        }
        for v in m.component_data_objects(Var)
    }
    state = to_json(m, return_dict=True, metadata={"variables": variables})
    if path is not None:
        with gzip.open(path, "wt", encoding="utf-8") as handle:
            json.dump(state, handle, allow_nan=False)
    return state


def variables_in(state):
    return state["__metadata__"]["other"]["variables"]


def restore_checkpoint(m, state):
    """Restore the same structure, including fixed flags, bounds and suffix values."""
    if isinstance(state, (str, Path)):
        with gzip.open(state, "rt", encoding="utf-8") as handle:
            state = json.load(handle)
    if variables_in(state).keys() != {v.name for v in m.component_data_objects(Var)}:
        raise ValueError("Checkpoint variables differ. Use apply_partial_warm_start.")
    # The serializer updates existing suffix maps, so stale duals must go first.
    for suffix in m.component_objects(Suffix):
        suffix.clear()
    from_json(m, sd=state)


def apply_partial_warm_start(m, state):
    """Load compatible free values only. New specifications take precedence."""
    source = variables_in(state)
    missing, skipped = [], []
    loaded = 0
    for var in m.component_data_objects(Var):
        old = source.get(var.name)
        if old is None:
            missing.append(var.name)
            continue
        x = old["value"]
        if (
            var.fixed
            or x is None
            or not math.isfinite(x)
            or old["index"] != repr(var.index())
            or old["units"] != str(var.get_units())
            or x not in var.domain
            or (var.lb is not None and x < var.lb)
            or (var.ub is not None and x > var.ub)
        ):
            skipped.append(var.name)
            continue
        var.set_value(x)
        loaded += 1
    return {"loaded": loaded, "missing": missing, "skipped": skipped}
