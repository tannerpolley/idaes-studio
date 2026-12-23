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
"""Render trusted symbols and literal parameter data in standalone scripts."""

from inspect import getsource

from ..databank import eos_activity
from ..databank.contracts import PackageSpec
from ..databank.expand import Call, Inline, Ref, Units, expand
from .units_parse import render_units


def standalone_source(module):
    source = getsource(module)
    source = source[source.index('"""') :]
    assert "idaes.studio" not in source and "idaes_studio" not in source
    return source + "\n\n"


def render_databank(expr, spec_dict):
    def render(v):
        if isinstance(v, Ref):
            return expr.reference(v.ref)
        if isinstance(v, Units):
            return render_units(v.expr)
        if isinstance(v, Call):
            if "epcsaft" not in expr.preamble:
                from ..databank import epcsaft_package

                expr.preamble["epcsaft"] = standalone_source(epcsaft_package)
            return f"epcsaft_configuration(**{render(v.kwargs)})"
        if isinstance(v, Inline):
            if "activity" not in expr.preamble:
                expr.preamble["activity"] = standalone_source(eos_activity)
            return v.name
        if isinstance(v, tuple):
            return "(" + ", ".join(map(render, v)) + (",)" if len(v) == 1 else ")")
        if isinstance(v, list):
            return "[" + ", ".join(map(render, v)) + "]"
        if isinstance(v, dict):
            return (
                "{" + ", ".join(f"{render(k)}: {render(x)}" for k, x in v.items()) + "}"
            )
        return repr(v)

    return render(expand(PackageSpec.model_validate(spec_dict)).tree)
