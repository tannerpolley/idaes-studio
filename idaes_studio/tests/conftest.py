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

from pathlib import Path

import pytest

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
