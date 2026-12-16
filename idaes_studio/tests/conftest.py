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
