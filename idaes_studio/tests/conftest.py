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
def connected_flash(request, tmp_path):
    """The example flowsheet with Peng–Robinson, by default for toluene and benzene."""
    from idaes_studio.kernel.builder import build_model
    from idaes_studio.workspace import load_flowsheet

    source = Path(__file__).resolve().parents[1] / "examples/epcsaft_flash"
    text = (source / "flowsheet.yaml").read_text(encoding="utf-8")
    compound, T = getattr(request, "param", ("toluene", 368))
    text = text.replace("c_1_propanol", compound).replace("value: 353", f"value: {T}")
    (tmp_path / "flowsheet.yaml").write_text(text, encoding="utf-8")
    doc = load_flowsheet(tmp_path)
    spec = doc.property_packages["thermo"].config["$databank"]
    spec.update(
        method="peng_robinson",
        bounds={"temperature": [298.15, T, 500]},
        bips=[dict(pair=spec["components"], kij=0)],
    )
    return build_model(doc, tmp_path)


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
