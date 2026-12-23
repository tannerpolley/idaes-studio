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

import runpy
import subprocess
import sys
from pathlib import Path

import pytest
from pyomo.environ import Var

from idaes_studio import databank
from idaes_studio.workspace import (
    FlowsheetDocument,
    export_python,
    init_project,
    save_flowsheet_atomic,
)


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


@pytest.mark.component
@pytest.mark.solver
def test_export_initializes_in_flow_order(tmp_path):
    """The script starts connected units like the kernel, whatever their order."""

    def heater():
        return dict(
            type_id="idaes.models.unit_models:Heater",
            config={"property_package": {"$ref": "thermo"}},
        )

    def fix(target, value):
        return dict(target=target, value=value)

    specs = [fix("second.heat_duty[0]", 1000)]
    for name, T in (("first", 400), ("alone", 420)):
        specs += [
            fix(name + ".inlet.flow_mol[0]", 7),
            fix(name + ".inlet.pressure[0]", 1e5),
            fix(name + ".inlet.temperature[0]", T),
            fix(name + ".inlet.mole_frac_comp[0,benzene]", 0.3),
            fix(name + ".inlet.mole_frac_comp[0,toluene]", 0.7),
            fix(name + ".outlet.temperature[0]", T + 50),
        ]
    spec = dict(method="ideal", components=["benzene", "toluene"], phases="V")
    checked = databank.validate_package(spec)
    init_project(tmp_path)
    doc = FlowsheetDocument(
        property_packages={
            "thermo": dict(
                type_id=checked.type_id,
                config=checked.model_dump(mode="json")["config"],
            )
        },
        units={name: heater() for name in ("second", "first", "alone")},
        arcs=dict(s=dict(source="first.outlet", destination="second.inlet")),
        specs=specs,
    )
    save_flowsheet_atomic(tmp_path, doc)
    path = export_python(tmp_path).path
    fs = runpy.run_path(path)["build_model"]().fs
    assert fs.second.inlet.temperature[0].value == pytest.approx(450)
    assert fs.second.inlet.flow_mol[0].value == pytest.approx(7)
    assert not fs.second.inlet.temperature[0].fixed
    assert fs.alone.heat_duty[0].value > 1000
