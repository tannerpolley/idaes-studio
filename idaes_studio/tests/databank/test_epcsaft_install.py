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
"""Detect each kind of ePC-SAFT installation, and explain it before any model is built."""

import json
import os
import subprocess
import sys
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from idaes_studio.contracts.diagnostics import DiagnosticsReport
from idaes_studio.contracts.mcp_io import SolveRunRecord
from idaes_studio.contracts.workstation import PropertyPackageInfo
from idaes_studio.databank import epcsaft_store, store, validate_package
from idaes_studio.databank.contracts import PackageSpec
from idaes_studio.databank.expand import expand
from idaes_studio.kernel.builder import build_model
from idaes_studio.workspace import FlowsheetDocument, generate_python

pytestmark = pytest.mark.unit
PAIR = ["benzene", "toluene"]
ENGINE = """
from pathlib import Path
def installed_packet_root():
    return Path(__file__).parent / "packets"
"""
PROBE = """
import json, sys
sys.modules.update({name: None for name in %r})
from idaes_studio.databank import epcsaft_store, validate_package
state = epcsaft_store.capability()
light = "idaes" not in sys.modules
result = validate_package(dict(method="epc_saft", components=["benzene", "toluene"]))
legacy = validate_package(dict(method="peng_robinson", components=["benzene", "toluene"]))
print(json.dumps([state.installed, state.usable, state.reason, light, legacy.ok,
    [i.model_dump() for i in result.issues]]))
"""


def install(path, engine=ENGINE, bridge=None, packets=True):
    """Put stand-ins for the two packages ahead of any real installation."""
    (path / "epcsaft").mkdir()
    (path / "epcsaft" / "__init__.py").write_text(engine)
    (path / "epcsaft" / "parameters.py").write_text("document_mapping = None")
    (path / "epcsaft" / "idaes.py").write_text("PropertyExternalFunction = None")
    if packets:
        for packet in epcsaft_store.packet_ids():
            file = path / "epcsaft" / "packets" / packet / "parameters"
            file.mkdir(parents=True)
            (file / "parameters.json").write_text("{}")
    if bridge is not None:
        (path / "epcsaft_pse").mkdir()
        (path / "epcsaft_pse" / "__init__.py").write_text(bridge)


@pytest.mark.parametrize(
    "case, installed, reason",
    [
        ("absent", False, "Not installed. Install the ePC-SAFT Engine"),
        ("packets", True, "The installed Engine has no bundled parameters."),
        ("bridge", True, "The Engine is installed, but epcsaft-pse is missing."),
        ("import", True, "could not be loaded: libnative.so: cannot open"),
        ("panic", True, "could not be loaded: native panic"),
        ("exit", True, "could not be loaded: SystemExit"),
        ("configuration", True, "could not be loaded: incompatible bridge"),
    ],
)
def test_installations(case, installed, reason, tmp_path):
    hidden = []
    if case == "absent":
        hidden = ["epcsaft", "epcsaft_pse"]
    elif case == "packets":
        # The published C++ build has the same version but no packets.
        install(tmp_path, packets=False)
    elif case == "bridge":
        hidden = ["epcsaft_pse"]
        install(tmp_path)
    elif case == "configuration":
        install(tmp_path, bridge="raise RuntimeError('incompatible bridge')")
    else:
        failure = {
            "import": "raise ImportError('libnative.so: cannot open\\nmore detail')",
            "panic": "class Panic(BaseException): pass\nraise Panic('native panic')",
            "exit": "raise SystemExit",
        }[case]
        install(tmp_path, engine=failure)
    run = subprocess.run(
        [sys.executable, "-c", PROBE % hidden],
        env={**os.environ, "PYTHONPATH": str(tmp_path)},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert run.returncode == 0, run.stderr
    found, usable, message, light, legacy, issues = json.loads(
        run.stdout.splitlines()[-1]
    )
    assert found == installed and not usable and reason in message
    assert "more detail" not in message
    # Detection must not load IDAES or the Engine for users without them.
    assert light or case not in ("absent", "bridge", "packets")
    assert legacy
    assert [(i["code"], i["severity"], i["message"]) for i in issues] == [
        ("METHOD_UNAVAILABLE", "error", message)
    ]


def check(components=PAIR, **fields):
    result = validate_package(
        dict(method="epc_saft", components=list(components), **fields)
    )
    issues = {(i.severity, i.code): i for i in result.issues}
    assert len(issues) == len(result.issues)
    return result, issues


def test_interactions(fake_engine):
    result, issues = check()
    assert result.ok and issues.keys() == {("warning", "MISSING_BIP")}
    assert issues["warning", "MISSING_BIP"].message == (
        "No sourced kᵢⱼ for Benzene–Toluene. Using 0 until you enter a value."
    )
    (row,) = result.bips
    assert row.cells["kij"].model_dump() == {"value": 0, "origin": "default"}

    result, issues = check(["ethanol", "n_butane"])
    (row,) = result.bips
    assert not issues and row.source == epcsaft_store.PAIR_PACKET
    assert row.cells["kij"].model_dump() == {"value": 0.028, "origin": "databank"}

    result, issues = check(
        ["ethanol", "n_butane"], bips=[dict(pair=["n_butane", "ethanol"], kij=0.01)]
    )
    assert not issues
    assert result.bips[0].cells["kij"].model_dump() == {
        "value": 0.01,
        "origin": "override",
    }


def test_limits(fake_engine):
    tc = store.compound_data("benzene")["tc"]["value"]
    # The defaults stay below the lower critical temperature.
    result, issues = check()
    assert result.bounds.temperature[2] == pytest.approx(tc - 1)
    result, _ = check(phases="V")
    assert result.bounds.temperature[2] == 1000

    # n-Butane data start at 200 K, above the critical temperature of methane.
    result, issues = check(["methane", "n_butane"])
    low, nominal, high = result.bounds.temperature
    assert low <= nominal <= high and low < high
    assert not result.ok
    assert [k for k in issues if k[0] == "error"] == [("error", "SUPERCRITICAL_COMPONENT")]
    issue = issues["error", "SUPERCRITICAL_COMPONENT"]
    assert issue.components == ["methane"] and issue.message == (
        "Methane is above its critical temperature (190.56 K) wherever the heat "
        "capacity data apply. Choose vapor only or other compounds."
    )
    assert check(["methane", "n_butane"], phases="V")[0].ok

    bounds = {"temperature": [300, 400, tc]}
    result, issues = check(bounds=bounds)
    assert result.ok and issues["warning", "SUPERCRITICAL_COMPONENT"].components == [
        "benzene"
    ]
    result, issues = check(bounds={"temperature": [300, tc, tc + 5]})
    message = issues["error", "SUPERCRITICAL_COMPONENT"].message
    assert not result.ok and message == (
        "Benzene is above its critical temperature (562.05 K). "
        "Lower the nominal temperature or choose vapor only."
    )
    result, _ = check(bounds={"temperature": [300, tc, tc + 5]}, phases="V")
    assert result.ok

    result, issues = check(
        ["benzene"], phases="V", bounds={"temperature": [300, 400, 1200]}
    )
    assert not result.ok and issues["error", "RANGE_OUTSIDE_VALIDITY"].message == (
        "Heat capacity data for Benzene cover 50–1000 K. Narrow the temperature range."
    )


def test_compounds(fake_engine):
    result, issues = check(["benzene", "n_hexadecane_missing"])
    assert ("error", "UNKNOWN_COMPONENT") in issues
    result, issues = check(["benzene", "acetone"])
    issue = issues["error", "NO_EPCSAFT_PARAMETERS"]
    assert issue.message == "No bundled ePC-SAFT parameters for Acetone."
    assert issue.components == ["acetone"] and not result.ok
    with pytest.raises(ValueError, match="No bundled ePC-SAFT parameters for Acetone"):
        expand(PackageSpec(method="epc_saft", components=["benzene", "acetone"]))
    assert store.get_compound("benzene").epc_saft_data
    assert not store.get_compound("acetone").epc_saft_data

    _, issues = check(["benzene"])
    assert ("error", "SINGLE_COMPONENT_VL") in issues
    for phases in "LV":
        assert check(["benzene"], phases=phases)[0].ok


def test_missing_engine_stops_the_build(monkeypatch):
    """A saved project explains the missing Engine and never uses another method."""
    reason = "Not installed. Install the ePC-SAFT Engine"
    monkeypatch.setattr(
        epcsaft_store,
        "capability",
        lambda: epcsaft_store.Capability(False, False, reason),
    )
    doc = FlowsheetDocument(
        property_packages=dict(
            thermo=dict(
                type_id="idaes.models.properties.modular_properties.base.generic_property:GenericParameterBlock",
                config={"$databank": dict(method="epc_saft", components=PAIR)},
            )
        )
    )
    for build in (lambda: build_model(doc, "."), lambda: generate_python(doc)):
        with pytest.raises(ValueError, match=reason):
            build()


def test_states_and_columns():
    for state in ("FpcTP", "FPhx", "PH"):
        with pytest.raises(ValidationError):
            PackageSpec(method="epc_saft", components=PAIR, state=state)
    column = dict(
        type_id="distillation:TrayColumn",
        config=dict(
            number_of_trays=5,
            feed_tray_location=3,
            property_package={"$ref": "thermo"},
            condenser_temperature_spec={
                "$ref": "idaes.models_extra.column_models.condenser:TemperatureSpec.atBubblePoint"
            },
        ),
    )

    def document(method):
        package = {"$databank": dict(method=method, components=PAIR)}
        return FlowsheetDocument(
            property_packages=dict(
                thermo=dict(
                    type_id="idaes.models.properties.modular_properties.base.generic_property:GenericParameterBlock",
                    config=package,
                )
            ),
            units=dict(column=column),
        )

    document("peng_robinson")
    with pytest.raises(ValidationError, match="do not support ePC-SAFT packages yet"):
        document("epc_saft")


def test_saved_records_without_new_fields():
    run = dict(
        job_id="a",
        rev=1,
        state_seq=1,
        struct_hash="",
        actor="human",
        mode="simulate",
        status="converged",
        started_at="2026-01-01T00:00:00Z",
        finished_at="2026-01-01T00:00:01Z",
    )
    assert SolveRunRecord.model_validate(run).property_engines == {}
    assert DiagnosticsReport.model_validate(dict(dof=0)).property_checks == []
    package = dict(name="thermo", type_id="a:B", components=[], phases=[])
    assert PropertyPackageInfo.model_validate(package).provenance is None


@pytest.mark.parametrize(
    "ending, expected",
    [
        ("", "vapor"),
        ("EXIT: Invalid number in NLP function or derivative detected.", "vapor"),
        ("EXIT: Maximum Number of Iterations Exceeded.", None),
    ],
)
def test_solve_error(ending, expected):
    line = "epcsaft_property:branch_mismatch:requested=1:returned=0:T=299.7781:P=3000000:stable_root_count=1\n"
    message = epcsaft_store.solve_error(
        "EXIT: Optimal Solution Found.\n\t" + line + ending
    )
    if expected is None:
        assert message is None
    else:
        assert message == (
            "The Engine found no distinct vapor at 299.78 K and 3000000 Pa. "
            "Cold liquid under pressure, hot gas and supercritical compounds can have "
            "only one phase. Change the stream conditions, or use a liquid-only or "
            "vapor-only package."
        )
        # The interface replaces longer messages.
        assert len(message) <= 240
    assert epcsaft_store.solve_error("EXIT: Restoration Failed!") is None
    # An initializer raises the message, and the log ends with an earlier success.
    raised = epcsaft_store.solve_error("EXIT: Optimal Solution Found.", raised=line)
    assert raised.startswith("The Engine found no distinct vapor at 299.78 K")
    assert "heat capacity" in epcsaft_store.solve_error(
        "epcsaft_property:OutsideInterval:2:1: thermochemistry interval at T=1010 K"
    )


@pytest.mark.unit
@pytest.mark.parametrize(
    "direct, name",
    [
        (dict(url="file:///home/me/epcsaft", vcs_info=dict(vcs="git", commit_id="a" * 40)), "commit " + "a" * 40),
        (dict(url="https://example.org/e.git", vcs_info=dict(vcs="git", commit_id="main")), "installed:0.2.2"),
        (None, "installed:0.2.2"),
    ],
)
def test_identity_of_a_git_install(direct, name, monkeypatch):
    engine = SimpleNamespace(
        __version__="0.2.2", provenance=lambda: ("installed:0.2.2", "f" * 64)
    )
    text = direct and json.dumps(direct)
    monkeypatch.setitem(sys.modules, "epcsaft", engine)
    monkeypatch.setattr(
        epcsaft_store, "distribution", lambda _: SimpleNamespace(read_text=lambda _: text)
    )
    identity = epcsaft_store.engine_identity.__wrapped__()
    assert identity == f"epcsaft 0.2.2 ({name}, SHA-256 {'f' * 64})"
