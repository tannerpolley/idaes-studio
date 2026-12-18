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
"""Stage two starting-value repairs and their reported methods."""

from unittest.mock import Mock

import networkx as nx
import pytest
from idaes.core import FlowsheetBlock
from idaes.models.properties.activity_coeff_models.BTX_activity_coeff_VLE import (
    BTXParameterBlock,
)
from idaes.models.unit_models import Feed, Heater
from pyomo.common.collections import ComponentMap
from pyomo.environ import Block, ConcreteModel, Constraint, Var

from idaes_studio.recovery.initialization import _linked_inlet, _seed_acyclic, _unit

pytestmark = pytest.mark.unit


def test_domain_reset_before_legacy():
    m = ConcreteModel()
    u = m.unit = Block()
    u.x = Var(initialize=4)
    u.target = Var(initialize=2)
    u.target.fix(3)
    u.eq = Constraint(expr=u.x**0.5 == u.target)
    u.x.set_value(-1)
    u.initialize = Mock()
    result = _unit(u, Mock())
    u.initialize.assert_called_once()
    assert u.x.value == 4 and u.target.value == 3 and u.target.fixed
    assert result.method == "domain_reset_initialize" and result.status == "ok"
    assert "defaults" in result.message
    assert _unit(u, Mock()).method == "legacy_initialize"


@pytest.fixture
def flowsheet():
    m = ConcreteModel()
    f = m.fs = FlowsheetBlock(dynamic=False)
    f.p = BTXParameterBlock()
    f.other = BTXParameterBlock()
    f.feed = Feed(property_package=f.p)
    f.feed.flow_mol.fix(7)
    f.feed.temperature.fix(365)
    f.heater = Heater(property_package=f.p)
    f.second = Heater(property_package=f.other)
    return f


def test_feed_seed_only_matching_package(flowsheet):
    f = flowsheet
    graph = nx.DiGraph()
    graph.add_edges_from([(f.feed, f.heater), (f.feed, f.second)])
    f.heater.outlet.temperature.fix(390)
    f.second.inlet.temperature[0].set_value(310)
    (result,) = _seed_acyclic(graph, [f.heater, f.second], ComponentMap())
    assert f.heater.inlet.temperature[0].value == 365
    assert f.heater.outlet.temperature[0].value == 390
    assert f.second.inlet.temperature[0].value == 310
    assert result.unit_id == "heater" and result.method == "feed_seeded"
    assert result.status == "ok" and "feed" in result.message


def test_transfer_propagates_and_restores_specs(flowsheet, monkeypatch):
    f = flowsheet
    u = f.second
    cv = u.control_volume
    inlet = u.inlet.temperature[0]
    u.inlet.fix()
    inlet.unfix()
    assert _linked_inlet(u, Mock()) is None
    f.transfer = Constraint(expr=inlet == f.feed.temperature[0])
    monkeypatch.setattr(u, "default_initializer", Mock())
    result = _linked_inlet(u, Mock())
    assert inlet.value == 365 and not inlet.fixed and u.inlet.pressure[0].fixed
    assert cv.properties_out[0].temperature.value == 365
    assert result.method == "transfer_propagated" and result.status == "ok"
    assert "transfer" in result.message
