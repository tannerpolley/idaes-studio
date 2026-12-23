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
"""Shared paths for Studio tests."""

import os
from pathlib import Path

import pytest

from idaes_studio.databank import epcsaft_store


def pytest_report_header(config):
    engine = epcsaft_store.capability()
    return "ePC-SAFT Engine: " + (engine.reason or epcsaft_store.engine_identity())


def pytest_runtest_setup(item):
    if item.get_closest_marker("epcsaft") is None:
        return
    reason = epcsaft_store.capability().reason
    if reason and os.environ.get("IDAES_STUDIO_REQUIRE_EPCSAFT") == "1":
        pytest.fail(f"The ePC-SAFT Engine is required. {reason}", pytrace=False)
    if reason:
        pytest.skip(reason)


@pytest.fixture
def connected_flash(tmp_path):
    """The example flowsheet with Peng–Robinson for toluene and benzene at 368 K."""
    from idaes_studio.kernel.builder import build_model
    from idaes_studio.workspace import load_flowsheet

    source = Path(__file__).resolve().parents[1] / "examples/epcsaft_flash"
    text = (source / "flowsheet.yaml").read_text(encoding="utf-8")
    text = text.replace("c_1_propanol", "toluene").replace("value: 353", "value: 368")
    (tmp_path / "flowsheet.yaml").write_text(text, encoding="utf-8")
    doc = load_flowsheet(tmp_path)
    spec = doc.property_packages["thermo"].config["$databank"]
    spec.update(
        method="peng_robinson",
        bounds={"temperature": [298.15, 368, 500]},
        bips=[dict(pair=spec["components"], kij=0)],
    )
    return build_model(doc, tmp_path)


MAPPED_UNIT = """
from pyomo.common.config import ConfigValue
from pyomo.environ import Var
from pyomo.network import Port
from idaes.core import UnitModelBlockData, declare_process_block_class

@declare_process_block_class("Mapped")
class MappedData(UnitModelBlockData):
    CONFIG = UnitModelBlockData.CONFIG()
    CONFIG.declare("inlet_list", ConfigValue(default=None))
    CONFIG.declare(
        "phase_outlet_map",
        ConfigValue(default={"Liq": "feed_liq", "Vap": "feed"}, domain=dict),
    )
    def build(self):
        super().build()
        self.flow = Var(initialize=1)
        for name in {
            "inlet", "feed_side", "outlet", *self.config.phase_outlet_map.values()
        }:
            port = Port()
            self.add_component(name, port)
            port.add(self.flow, "flow")
"""


@pytest.fixture
def studio_dir():
    return Path(__file__).resolve().parents[1]


@pytest.fixture
def studio_project_dir(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    for directory in ("custom", "snapshots", ".idaes-studio"):
        (project / directory).mkdir()
    return project


@pytest.fixture
def flowsheet_path(studio_project_dir):
    return studio_project_dir / "flowsheet.yaml"


@pytest.fixture
def mapped_project(studio_project_dir):
    """A project whose custom unit names its outlets by phase, as on newer IDAES."""
    (studio_project_dir / "custom" / "mapped.py").write_text(MAPPED_UNIT)
    return studio_project_dir
