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
"""Re-solve each exported document in a clean interpreter."""

import subprocess
import sys
from pathlib import Path

import pytest
from pyomo.environ import Var

from idaes_studio.workspace import export_python


@pytest.mark.solver
@pytest.mark.integration
def test_export_parity(tmp_path, solved):
    method, model = solved
    values = {
        v.name: v.value
        for v in model.component_data_objects(Var, active=True)
        if not v.fixed and v.value is not None
    }
    report = export_python(tmp_path, verify=True, reference_values=values)
    path = Path(report.path)
    print("PARITY", method, len(values), report.max_relative_error)
    assert report.max_relative_error < 1e-8
    assert all(
        prefix not in path.read_text() for prefix in ("idaes.studio", "idaes_studio")
    )
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            """import runpy,sys
runpy.run_path(sys.argv[1],run_name="__main__")
assert not any(k.startswith(("idaes_studio","idaes.studio")) for k in sys.modules)
""",
            str(path),
        ],
        stdout=subprocess.DEVNULL,
        check=True,
        timeout=90,
    )
