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
"""Check exact hook call sites, including helper functions and indexed rows."""

import pytest

pytest.importorskip("fastapi")

from idaes_studio.kernel.session import KernelSession
from idaes_studio.workspace import init_project


@pytest.mark.component
def test_hook_source(studio_project_dir):
    init_project(studio_project_dir)
    (studio_project_dir / "hooks.py").write_text(
        "import pyomo.environ as pyo\n"
        "def post_build(m):\n"
        "    m.fs.x = pyo.Var([0,1], initialize=2)\n"
        "    m.fs.y = pyo.Var(initialize=3)\n"
        "def helper(fs):\n"
        "    fs.balance = pyo.Constraint(expr=fs.x[0] == fs.y)\n"
        "def custom_constraints(m):\n"
        "    helper(m.fs)\n"
        "def custom_scaling(m):\n"
        "    m.fs.k = pyo.Var(initialize=1)\n"
    )
    view = KernelSession(studio_project_dir).projection
    assert {r.name: (r.origin, r.source) for r in view.variables + view.equations} == {
        "fs.x[0]": ("code", "hooks.py:3"),
        "fs.x[1]": ("code", "hooks.py:3"),
        "fs.y": ("code", "hooks.py:4"),
        "fs.balance": ("code", "hooks.py:6"),
        "fs.k": ("code", "hooks.py:10"),
    }
