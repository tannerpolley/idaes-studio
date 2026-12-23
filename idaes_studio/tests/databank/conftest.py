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
"""Exercise the installed data when available and the small pinned subset otherwise."""

import os
from pathlib import Path
from shutil import copyfile

import pytest
from idaes.core.util.model_statistics import degrees_of_freedom
from pyomo.contrib.solver.common.results import SolutionStatus
from pyomo.contrib.solver.solvers.ipopt import Ipopt

from idaes_studio import databank
from idaes_studio.databank import epcsaft_store, store
from idaes_studio.adapters.pipeline import initialize_flowsheet
from idaes_studio.kernel.builder import build_model
from idaes_studio.workspace import (
    FlowsheetDocument,
    init_project,
    load_flowsheet,
    save_flowsheet_atomic,
)


@pytest.fixture(scope="session")
def mini_data(tmp_path_factory):
    path = tmp_path_factory.mktemp("databank")
    for name in ("compounds.json", "bips.json"):
        copyfile(Path(__file__).parent / "fixtures" / ("mini_" + name), path / name)
    return path


@pytest.fixture(autouse=True)
def databank_dir(monkeypatch, mini_data):
    if (
        not os.environ.get("IDAES_STUDIO_DATABANK_DIR")
        and not (Path(databank.__file__).parent / "data" / "compounds.json").exists()
    ):
        monkeypatch.setenv("IDAES_STUDIO_DATABANK_DIR", str(mini_data))


@pytest.fixture
def fake_engine(monkeypatch):
    """Validate ePC-SAFT packages against a few records, with or without the Engine."""

    def cas(key):
        return store.compound_data(key)["cas"]

    keys = ("benzene", "toluene", "ethanol", "n_butane", "water", "methane")
    records = {cas(k): ("packet/1", k) for k in keys}
    pairs = {frozenset(map(cas, ("ethanol", "n_butane"))): 0.028}
    monkeypatch.setattr(
        epcsaft_store, "capability", lambda: epcsaft_store.Capability(True, True, None)
    )
    monkeypatch.setattr(epcsaft_store, "_records", lambda: (records, pairs))
    monkeypatch.setattr(epcsaft_store, "sources", dict)


METHODS = ("ideal", "peng_robinson", "srk", "nrtl", "uniquac", "iapws95", "helmholtz")


def case(method, atmospheric=False):
    pure = method in ("iapws95", "helmholtz")
    activity = method in ("nrtl", "uniquac")
    components = {"iapws95": ["water"], "helmholtz": ["carbon_dioxide"]}.get(
        method, ["ethanol", "water"] if activity else ["benzene", "toluene"]
    )
    spec = dict(method=method, components=components)
    if method == "srk":
        spec["bips"] = [dict(pair=components, kij=0.005)]
    pressure = 21000 if activity else 101325
    temperature = 320 if activity else 368
    if atmospheric:
        pressure, temperature = 101325, 300
    elif not pure:
        spec["bounds"] = {
            "pressure": [10000, pressure, 1000000],
            "temperature": [290, temperature, 330 if activity else 377],
            "flow": [0, 10, 1000],
        }
    result = databank.validate_package(spec)
    assert result.ok, result.issues

    def unit(kind):
        return dict(
            type_id="idaes.models.unit_models:" + kind,
            config={"property_package": {"$ref": "thermo"}},
        )

    def fix(target, value):
        return dict(target=target, value=value)

    units = {"process": unit("Heater" if pure else "Flash")}
    arcs = {}
    inlet = "process.inlet" if pure else "feed.outlet"
    specs = [fix(inlet + ".flow_mol[0]", 10), fix(inlet + ".pressure[0]", pressure)]
    if pure:
        specs.extend(
            [
                fix(inlet + ".enth_mol[0]", 5000 if method == "iapws95" else 20000),
                fix("process.heat_duty[0]", 1000),
            ]
        )
    else:
        units = {"feed": unit("Feed"), **units}
        arcs["stream"] = dict(source="feed.outlet", destination="process.inlet")
        specs.extend(
            [
                fix(inlet + ".temperature[0]", temperature),
                fix("process.heat_duty[0]", 0),
                fix("process.deltaP[0]", 0),
            ]
        )
        specs.extend(fix(f"{inlet}.mole_frac_comp[0,{k}]", 0.5) for k in components)
    # IPOPT 3.13.2 crashes in the exact Hessian evaluation for SRK cubic roots.
    options = {"hessian_approximation": "limited-memory"} if method == "srk" else {}
    return FlowsheetDocument(
        solver={"options": options},
        property_packages={
            "thermo": dict(
                type_id=result.type_id, config=result.model_dump(mode="json")["config"]
            )
        },
        units=units,
        arcs=arcs,
        specs=specs,
        initialization={
            "strategy": "legacy",
            "targets": list(units),
            "options": {"optarg": options},
        },
    )


@pytest.fixture(params=METHODS)
def solved(request, tmp_path):
    return solve_case(request.param, tmp_path)


@pytest.fixture(params=["nrtl", "uniquac"])
def atmospheric_flash(request, tmp_path):
    return solve_case(request.param, tmp_path, atmospheric=True)


def solve_case(method, tmp_path, atmospheric=False):
    init_project(tmp_path)
    save_flowsheet_atomic(tmp_path, case(method, atmospheric))
    doc = load_flowsheet(tmp_path)
    model = build_model(doc, tmp_path)
    assert degrees_of_freedom(model) == 0
    initialize_flowsheet(model, **doc.initialization)
    solver = Ipopt()
    solver.config.writer_config.linear_presolve = False
    solver.config.solver_options.update(doc.solver["options"])
    result = solver.solve(model)
    assert result.solution_status == SolutionStatus.optimal
    return method, model
