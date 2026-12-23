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
"""Package transfers are drawn from canvas metadata and never reach the model."""

from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("pydantic", minversion="2")

from idaes_studio.contracts import PatchRequest
from idaes_studio.kernel.session import _edit
from idaes_studio.workspace import init_project, load_flowsheet
from idaes_studio.workspace.schema import compute_struct_hash

HDA = Path(__file__).parents[1] / "examples/hda_membrane/flowsheet.yaml"
ENDS = ("F101.liq_outlet", "F102.inlet")


@pytest.mark.unit
def test_hda_declares_its_transfer_outside_the_model(tmp_path):
    doc = load_flowsheet(HDA)
    (transfer,) = doc.canvas["transfers"]
    assert (transfer["source"], transfer["destination"]) == ENDS
    assert "Set in model code" in transfer["note"]
    copied = init_project(tmp_path / "hda", template="hda_membrane")
    assert copied.canvas == doc.canvas

    canvas = {k: v for k, v in doc.canvas.items() if k != "transfers"}
    bare = doc.model_copy(update={"canvas": canvas})
    assert compute_struct_hash(bare) == compute_struct_hash(doc)
    # Every construction input is the same, so no arc or equation comes from it.
    assert bare.model_dump(exclude={"canvas"}) == doc.model_dump(exclude={"canvas"})
    assert len(doc.arcs) == 13
    assert not any(
        ENDS[0] in str(arc) or ENDS[1] in str(arc) for arc in doc.arcs.values()
    )


@pytest.mark.unit
def test_saving_a_layout_keeps_the_transfer():
    doc = load_flowsheet(HDA)
    layout = {"C102": {"x": 400, "y": 0}, "stream_routes": {}}
    request = PatchRequest.model_validate(
        {"expected_rev": 1, "ops": [{"op": "update_canvas_layout", "layout": layout}]}
    )
    # A layout never reads the model.
    model = SimpleNamespace(fs=None)
    edited, structural, _ = _edit(doc, request.ops, model)
    assert not structural
    assert edited.canvas == {**doc.canvas, **layout}
    assert compute_struct_hash(edited) == compute_struct_hash(doc)
