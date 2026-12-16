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
"""Real IDAES unit construction, network expansion and structural migration."""

import pytest
import pyomo.environ as pyo

pytest.importorskip("fastapi")

from idaes.studio.contracts.ops import PatchRequest
from idaes.studio.kernel.builder import build_model
from idaes.studio.kernel.session import KernelSession
from idaes.studio.workspace import FlowsheetDocument, save_flowsheet_atomic

UNIT = """
from pyomo.environ import Var, Constraint
from pyomo.network import Port
from idaes.core import UnitModelBlockData, declare_process_block_class

@declare_process_block_class("Branch")
class BranchData(UnitModelBlockData):
    def build(self):
        super().build()
        self.flow = Var(initialize=1)
        self.outflow = Var(initialize=1)
        self.balance = Constraint(expr=self.flow == self.outflow)
        self.port = Port()
        self.port.add(self.flow, "flow", rule=Port.Extensive)
"""


@pytest.fixture
def network(studio_project_dir):
    root = studio_project_dir
    (root / "custom" / "branch.py").write_text(UNIT)
    doc = FlowsheetDocument(
        units={k: {"type_id": "custom.branch:Branch"} for k in ("feed", "a", "b")},
        arcs={"first": {"source": "feed.port", "destination": "a.port"}},
    )
    save_flowsheet_atomic(root, doc)
    return root


@pytest.mark.component
def test_rebuild_extensive_split(network, monkeypatch):
    # With a second outgoing arc Pyomo puts a sum on the source unit, outside
    # both expanded blocks. Removing the expanded block cannot remove that sum.
    expansion = type(pyo.TransformationFactory("network.expand_arcs"))
    original = expansion.apply_to
    expanded = []

    def counted(self, model, **kwargs):
        expanded.append(model)
        return original(self, model, **kwargs)

    monkeypatch.setattr(expansion, "apply_to", counted)
    session = KernelSession(network)
    assert session.projection.dof == 2
    for _ in range(20):
        for op, count, on_feed in [
            (
                dict(
                    op="add_arc",
                    name="second",
                    source="fs.feed.port",
                    destination="b.port",
                ),
                6,
                2,
            ),
            (dict(op="remove_arc", name="second"), 4, 1),
        ]:
            previous = session.model
            result = session.apply_patch(
                PatchRequest(expected_rev=session.rev, ops=[op])
            )
            assert result.dof_before == result.dof_after == 2
            assert session.model is not previous
            assert expanded[-1] is session.model
            assert (
                len(list(session.model.component_data_objects(pyo.Constraint))) == count
            )
            assert (
                len(list(session.model.fs.feed.component_data_objects(pyo.Constraint)))
                == on_feed
            )
    assert len(expanded) == len(set(map(id, expanded))) == 41


@pytest.mark.component
def test_warm_start(network):
    session = KernelSession(network)
    session.model.fs.feed.flow.set_value(7)
    result = session.apply_patch(
        PatchRequest(
            expected_rev=0,
            ops=[
                dict(op="add_unit", name="new", type_id="custom.branch:Branch"),
                dict(op="set_spec", target="a.flow", value=3),
            ],
        )
    )
    assert session.model.fs.feed.flow.value == 7
    assert session.model.fs.a.flow.fixed and session.model.fs.a.flow.value == 3
    report = result.diff_summary["warm_start"]
    assert report["loaded"] == 5
    assert set(report["missing"]) == {"fs.new.flow", "fs.new.outflow"}
    assert report["skipped"] == ["fs.a.flow"]
    tag = session.model._studio_tracker.origins["fs.feed.flow"]
    assert tag == {"origin": "code", "source": "custom/branch.py:10"}


@pytest.mark.component
def test_catalog_and_reaction_packages(studio_project_dir):
    modular = "idaes.models.properties.modular_properties"
    example = f"{modular}.examples.reactions.reaction_example"
    doc = FlowsheetDocument(
        property_packages={
            "pp": dict(
                type_id=f"{modular}:GenericParameterBlock",
                config={"$ref": f"{example}:thermo_configuration"},
            )
        },
        reaction_packages={
            "rp": dict(
                type_id=f"{modular}:GenericReactionParameterBlock",
                config={
                    "$ref": f"{example}:rxn_configuration",
                    "$override": {"property_package": {"$ref": "pp"}},
                },
            )
        },
        units={
            "H": dict(
                type_id="idaes.models.unit_models:Feed",
                config={"property_package": {"$ref": "pp"}},
            )
        },
    )
    model = build_model(doc, studio_project_dir)
    assert model.fs.H.config.property_package is model.fs.pp
    assert model.fs.rp.config.property_package is model.fs.pp
    assert set(model.fs.rp.rate_reaction_idx) == {"R1"}
