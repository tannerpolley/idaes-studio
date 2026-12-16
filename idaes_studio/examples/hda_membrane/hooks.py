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
"""HDA engineering assumptions, illustrative economics and initialization."""

from math import log

import pyomo.environ as pyo
from pyomo.environ import units as u
from idaes.core.scaling import AutoScaler, set_scaling_factor
from idaes.models.properties.modular_properties.base.generic_property import (
    _init_Tbub,
    _init_Tdew,
)
from idaes.models.properties.modular_properties.phase_equil import SmoothVLE

HYDROGEN_RATIO = 3


def conversion(temperature_k):
    """Illustrative local conversion curve over the specified heater range."""
    return 0.75 + 0.001 * (temperature_k - 800)


def post_build(m):
    """Connect the aromatic-only liquid across the property-package boundary."""
    f = m.fs
    for flash in (f.F101, f.F102):
        for states in (
            flash.control_volume.properties_in,
            flash.control_volume.properties_out,
        ):
            state = states[0]
            for name in ("_mole_frac_tdew", "_mole_frac_tbub"):
                fractions = state.component(name)
                if fractions is not None:
                    for var in fractions.values():
                        var.setub(1)
                    for j in ("benzene", "toluene"):
                        fractions["Vap", "Liq", j].setlb(1e-20)
    # LogBubbleDew defines zero liquid fractions for vapor-only gases.
    # Eliminate the redundant bound/equality pair to preserve constraint independence.
    for states in (
        f.F101.control_volume.properties_in,
        f.F101.control_volume.properties_out,
    ):
        for j in ("hydrogen", "methane"):
            index = ("Vap", "Liq", j)
            dummy = states[0].component("_mole_frac_tdew")[index]
            dummy.domain = pyo.Reals
            dummy.setlb(None)
            dummy.fix(0)
            states[0].eq_temperature_dew[index].deactivate()
    # Keep the subcooled-inlet smooth maximum above the bubble point even
    # after the smooth minimum, with negligible artificial vapor enthalpy.
    f.F102.control_volume.properties_in[0].eps_1_Vap_Liq.set_value(0.002)
    f.F102.control_volume.properties_in[0].eps_2_Vap_Liq.set_value(0.00005)
    f.F101.control_volume.properties_in[0].eps_2_Vap_Liq.set_value(0.002)
    a, b = f.F101.liq_outlet, f.F102.inlet
    f.liquid_transfer = pyo.ConstraintList()
    for j in ("benzene", "toluene"):
        f.liquid_transfer.add(a.flow_mol_comp[0, j] == b.flow_mol_comp[0, j])
    f.liquid_transfer.add(a.temperature[0] == b.temperature[0])
    f.liquid_transfer.add(a.pressure[0] == b.pressure[0])


def custom_constraints(m):
    """Specify conversion and makeup hydrogen at fixed reactor feed ratio."""
    f = m.fs
    reactants = f.R101.inlet.flow_mol_comp
    f.conversion = pyo.Expression(expr=conversion(f.H101.outlet.temperature[0] / u.K))
    f.convert_toluene = pyo.Constraint(
        expr=f.R101.control_volume.rate_reaction_extent[0, "HDA"]
        == f.conversion * reactants[0, "toluene"]
    )
    f.makeup = pyo.Constraint(
        expr=reactants[0, "hydrogen"] == HYDROGEN_RATIO * reactants[0, "toluene"]
    )
    if not hasattr(f, "MEM101"):
        return  # The matched no-membrane simulation needs no costing block.
    f.ECON = e = pyo.Block(doc="Illustrative annual margin, USD/year")
    rate = u.mol / u.s
    e.benzene_rate = pyo.Expression(expr=f.BENZ.inlet.flow_mol_comp[0, "benzene"])
    e.purity = pyo.Expression(expr=f.BENZ.properties[0].mole_frac_comp["benzene"])
    e.h2_loss = pyo.Expression(expr=f.FUEL.inlet.flow_mol_comp[0, "hydrogen"])
    # USD/mol, USD/kWh and annual USD/m². Only H2 and methane earn a fuel credit.
    e.sales = pyo.Expression(expr=0.14 * e.benzene_rate / rate)
    e.fuel_credit = pyo.Expression(
        expr=(0.004 * f.FUEL.inlet.flow_mol_comp[0, "methane"] + 0.001 * e.h2_loss)
        / rate
    )
    e.feed_cost = pyo.Expression(
        expr=(
            0.047 * f.T_FEED.flow_mol_comp[0, "toluene"]
            + 0.006 * f.M101.H_FEED.flow_mol_comp[0, "hydrogen"]
        )
        / rate
    )
    e.utilities = pyo.Expression(
        expr=(
            0.08 * (f.C101.work_mechanical[0] + f.C102.work_mechanical[0])
            + 0.018 * (f.H101.heat_duty[0] + f.F102.heat_duty[0])
        )
        / (1000 * u.W)
    )
    e.annualized_membrane = pyo.Expression(expr=3000 * f.MEM101.area / u.m**2)
    e.annual_profit = pyo.Expression(
        expr=8000 * (3600 * (e.sales + e.fuel_credit - e.feed_cost) - e.utilities)
        - e.annualized_membrane
    )

    e.profit_millions = pyo.Expression(expr=e.annual_profit / 1e6)


def objective(m):
    """Annual profit in illustrative USD/year, to maximize."""
    return m.fs.ECON.annual_profit


def custom_scaling(m):
    """Scale the square simulation before introducing any inequalities."""
    # The kernel requests scaling before its initialization stage. A finite
    # starting state is required to form the Jacobian in either hook order.
    custom_init(m)
    if hasattr(m.fs, "MEM101"):
        m.fs.MEM101.default_scaler().scale_model(m.fs.MEM101)
    scaler = AutoScaler()
    scaler.scale_variables_by_magnitude(m)
    for var in m.component_data_objects(pyo.Var):
        if var.parent_component().local_name in ("heat", "work", "work_isentropic"):
            set_scaling_factor(var, 1e-4, overwrite=True)
        elif var.parent_component().local_name == "deltaP":
            set_scaling_factor(var, 1e-5, overwrite=True)
    scaler.scale_constraints_by_jacobian_norm(m)


def _seed(state, flows, temperature, pressure):
    """Set the primary and secondary FcTP variables without changing specs."""
    for var, guess in [(state.temperature, temperature), (state.pressure, pressure)]:
        if not var.fixed:
            var.set_value(guess)
    for j, amount in zip(state.component_list, flows):
        if not state.flow_mol_comp[j].fixed:
            state.flow_mol_comp[j].set_value(amount)
    for j in state.component_list:
        if state.mole_frac_comp[j].fixed:
            continue
        state.mole_frac_comp[j].set_value(
            pyo.value(state.flow_mol_comp[j] / state.flow_mol)
        )
    if len(state.phase_list) == 2:
        if state.is_property_constructed("temperature_bubble"):
            _init_Tbub(state, u.K)
        _init_Tdew(state, u.K)
        SmoothVLE.calculate_teq(state, ("Vap", "Liq"))
    else:
        state.phase_frac[state.phase_list.first()].set_value(1)
    state.params.config.state_definition.state_initialization(state)
    for name in ("mole_frac_comp", "mole_frac_phase_comp"):
        logarithms = state.component("log_" + name)
        if logarithms is not None:
            for i, var in logarithms.items():
                var.set_value(log(pyo.value(state.component(name)[i])))
    if state.component("pr_definition") is not None:
        for i, con in state.pr_definition.items():
            state.pr_domain[i].set_value(pyo.value(con.expr.arg(1)))


def custom_init(m):
    """Seed the two recycles and propagate a nominal process pass in flow order."""
    f = m.fs
    # Preserve an existing warm start, including user-driven specification flips.
    if (
        f.F101.control_volume.properties_in[0].temperature_dew["Vap", "Liq"].value
        is not None
    ):
        return
    # Flow vectors follow the package order (benzene, toluene, hydrogen, methane).
    tol, h2 = (0.0001, 1, 0.0001, 0.0001), (0.0001, 0.0001, 1.3, 0.01)
    recycle, recovered = (0.10, 0.01, 1.47, 1.45), (0.001, 0.0001, 0.24, 0.02)
    feed = tuple(sum(x) for x in zip(tol, h2, recycle, recovered))
    effluent = (0.86, 0.25, 2.25, 2.24)
    vapor = (0.15, 0.015, 2.25, 2.24)
    purge = tuple(0.35 * x for x in vapor)
    fuel = tuple(x - y for x, y in zip(purge, recovered))
    _seed(f.T_FEED.properties[0], tol, 510, 8e5)
    _seed(f.M101.toluene_feed_state[0], tol, 510, 8e5)
    _seed(f.M101.H_FEED_state[0], h2, 330, 8e5)
    _seed(f.M101.recycle_state[0], recycle, 350, 8e5)

    _seed(f.M101.mixed_state[0], feed, 430, 8e5)
    for unit, flows_in, flows_out, ti, to, pi, po in (
        (f.H101, feed, feed, 430, 800, 8e5, 8e5),
        (f.R101, feed, effluent, 800, 920, 8e5, 8e5),
        (f.F101, effluent, effluent, 920, 320, 8e5, 6e5),
        (f.C101, recycle, recycle, 320, 350, 6e5, 8e5),
        (f.F102, (0.71, 0.235), (0.71, 0.235), 320, 350, 6e5, 7e4),
    ):
        _seed(unit.control_volume.properties_in[0], flows_in, ti, pi)
        _seed(unit.control_volume.properties_out[0], flows_out, to, po)
        if unit is f.C101:
            _seed(unit.properties_isentropic[0], flows_in, ti + 0.8 * (to - ti), po)
            unit.ratioP[0].set_value(po / pi)
    _seed(f.S101.mixed_state[0], vapor, 320, 6e5)
    _seed(f.S101.purge_state[0], purge, 320, 6e5)
    _seed(f.S101.recycle_state[0], recycle, 320, 6e5)
    if hasattr(f, "MEM101"):
        _seed(f.MEM101.feed[0], purge, 320, 6e5)
        _seed(f.MEM101.retentate_state[0], fuel, 320, 6e5)
        _seed(f.MEM101.permeate_state[0], recovered, 320, 1e5)
        _seed(f.C102.control_volume.properties_in[0], recovered, 320, 1e5)
        _seed(f.C102.control_volume.properties_out[0], recovered, 670, 8e5)
        _seed(f.C102.properties_isentropic[0], recovered, 600, 8e5)
        f.C102.ratioP[0].set_value(8)
        _seed(f.M101.recovered_state[0], recovered, 670, 8e5)
    _seed(f.FUEL.properties[0], fuel if hasattr(f, "MEM101") else purge, 320, 6e5)
    _seed(f.BENZ.properties[0], (0.5, 0.09), 350, 7e4)
    _seed(f.TOL_BOT.properties[0], (0.21, 0.145), 350, 7e4)
