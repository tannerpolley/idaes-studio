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
"""Discovery, artwork and interrogator regression tests."""

from pathlib import Path

import idaes
import pytest
import pyomo.environ as pyo
from pyomo.network import Port

pytest.importorskip("fastapi")
import yaml

from idaes.core import FlowsheetBlock
from idaes.models.properties.activity_coeff_models.BTX_activity_coeff_VLE import (
    BTXParameterBlock,
)
from idaes.models.unit_models import Mixer, Separator, Flash, HeatExchanger
from idaes.models.unit_models.flash import FlashData
from idaes_studio.adapters.catalog import catalog_search
from idaes_studio.workspace import load_custom_module


@pytest.mark.unit
def test_discovery_and_icons(studio_dir):
    entries = catalog_search(kind="unit", limit=500).entries
    ids = {entry.type_id for entry in entries}
    assert len(ids) == len(entries) == 86
    assert sum(i.startswith("idaes.models.unit_models.") for i in ids) == 29
    assert sum(i.startswith("idaes.models_extra.") for i in ids) == 57
    assert {i.split(".")[-1] for i in ids if i.endswith(":FWHCondensing0D")} == {
        "feedwater_heater_0D:FWHCondensing0D",
        "feedwater_heater_0D_dynamic:FWHCondensing0D",
    }
    assert (
        catalog_search("GenericParameterBlock", kind="property").entries[0].name
        == "GenericParameterBlock"
    )
    assert catalog_search("GenericReactionParameterBlock", kind="reaction").total == 1
    icons = yaml.safe_load((studio_dir / "icon_map.yaml").read_text())
    assert icons["units"].keys() <= ids
    assert icons["fallback"]["anchors"]["retentate"] == "right"
    paths = {
        path
        for item in icons["units"].values()
        for path in (item["icon"], *item.get("variants", []))
        if path != "generic"
    }
    root = Path(idaes.__file__).parents[1]
    expected = {
        str(p.relative_to(root))
        for directory in ("models", "models_extra/power_generation")
        for p in (root / "idaes" / directory / "unit_models/icons").glob("*.svg")
    }
    assert paths == expected
    assert len(paths) == 36


@pytest.mark.unit
def test_project_discovery_is_static_and_refreshes(studio_project_dir):
    path = studio_project_dir / "custom" / "membrane.py"
    path.write_text("""
raise RuntimeError('this file must not execute during discovery')
STUDIO_META = {'description': 'Hydrogen recovery'}
@declare_process_block_class("Membrane")
class MembraneData(UnitModelBlockData):
    pass
""")
    entry = catalog_search("Hydrogen recovery", project_dir=studio_project_dir).entries[
        0
    ]
    assert entry.type_id == "custom.membrane:Membrane"
    assert entry.icon == "generic"
    path.write_text(path.read_text().replace("Membrane", "Replacement"))
    assert (
        catalog_search(
            "custom.membrane:Replacement", project_dir=studio_project_dir
        ).total
        == 1
    )
    assert (
        catalog_search("custom.membrane:Membrane", project_dir=studio_project_dir).total
        == 0
    )


@pytest.mark.component
@pytest.mark.parametrize("cls", [Mixer, Separator, Flash, HeatExchanger])
def test_dry_build_matches_real_ports(cls):
    m = pyo.ConcreteModel()
    m.fs = FlowsheetBlock(dynamic=False)
    m.fs.properties = BTXParameterBlock(
        valid_phase=("Liq", "Vap"), activity_coeff_model="Ideal"
    )
    package = {"property_package": m.fs.properties}
    config = (
        {"hot_side": package, "cold_side": package} if cls is HeatExchanger else package
    )
    m.fs.unit = cls(**config)
    real = {
        p.local_name for p in m.fs.unit.component_data_objects(Port, descend_into=False)
    }
    entry = catalog_search(cls.__name__, "unit", "ports", limit=1).entries[0]
    assert set(entry.ports) == real
    assert set(entry.config["port_directions"].values()) == {"in", "out"}
    assert "material flow terms" in entry.required_properties
    assert "dummy" not in entry.model_dump_json()


@pytest.mark.component
def test_config_and_failed_build_do_not_contaminate_cache():
    entry = catalog_search(
        "Mixer", "unit", "full", {"inlet_list": ["A", "B", "C"]}, 1
    ).entries[0]
    assert entry.ports == ["A", "B", "C", "outlet"]
    assert entry.config["port_directions"]["A"] == "in"
    failure = catalog_search(
        "Mixer", "unit", "full", {"not_an_option": True}, 1
    ).entries[0]
    assert "not_an_option" in failure.config["dry_build_error"]
    assert not catalog_search("Mixer", limit=1).entries[0].ports


@pytest.mark.component
def test_default_flash_ports():
    entry = catalog_search("Flash", "unit", "full", limit=1).entries[0]
    assert entry.config["port_directions"] == {
        "inlet": "in",
        "vap_outlet": "out",
        "liq_outlet": "out",
    }
    assert entry.config["port_anchors"] == {
        "inlet": "left",
        "vap_outlet": "top",
        "liq_outlet": "bottom",
    }


@pytest.mark.component
@pytest.mark.skipif(
    "phase_outlet_map" not in FlashData.CONFIG,
    reason="Requires an IDAES Flash with phase_outlet_map",
)
@pytest.mark.parametrize("liquid", ["feed_liq", "water", "feed"])
def test_flash_mapped_ports(liquid):
    mapping = {"Liq": liquid, "Vap": "steam"}
    entry = catalog_search(
        "Flash", "unit", "full", {"phase_outlet_map": mapping}, 1
    ).entries[0]
    assert entry.config["port_directions"] == {
        "inlet": "in",
        liquid: "out",
        "steam": "out",
    }
    assert entry.config["port_anchors"] == {
        "inlet": "left",
        liquid: "right",
        "steam": "right",
    }


@pytest.mark.component
def test_mapped_ports_from_resolved_config(mapped_project):
    """The custom unit has a default map, so stock IDAES covers the lookup."""
    load_custom_module("custom", mapped_project)

    def search(config):
        entry = catalog_search(
            "custom.mapped", "unit", "full", config, 1, project_dir=mapped_project
        ).entries[0]
        assert "dry_build_error" not in entry.config
        return entry.config["port_directions"], entry.config["port_anchors"]

    directions, anchors = search({})
    assert directions == {
        "inlet": "in",
        "feed_side": "unknown",
        "outlet": "out",
        "feed_liq": "out",
        "feed": "out",
    }
    assert anchors == {
        "inlet": "left",
        "feed_side": None,
        "outlet": "right",
        "feed_liq": "right",
        "feed": "right",
    }
    # Declared inlets keep their precedence over the map.
    directions, anchors = search({"inlet_list": ["feed_liq"]})
    assert (directions["feed_liq"], anchors["feed_liq"]) == ("in", "left")

    path = mapped_project / "custom" / "mapped.py"
    path.write_text(
        path.read_text() + "\nSTUDIO_META = {'port_directions': {'feed_liq': 'in'}}\n"
    )
    directions, anchors = search({})
    assert (directions["feed_liq"], anchors["feed_liq"]) == ("in", "left")
