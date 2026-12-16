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
"""Run the three HDA demonstrations without the Studio runtime."""

import json
from pathlib import Path

import yaml

import pyomo.environ as pyo
from pyomo.environ import value
from pyomo.network import Arc
from pyomo.contrib.solver.common.results import SolutionStatus
from pyomo.contrib.solver.solvers.ipopt import Ipopt
from pyomo.util.check_units import assert_units_consistent
from idaes.core import FlowsheetBlock
from idaes.core.scaling import get_scaling_factor
from idaes.models.properties.modular_properties.eos.ceos import Cubic
from idaes.core.util import DiagnosticsToolbox
from idaes.core.util.model_statistics import degrees_of_freedom
from idaes.models.properties.modular_properties.base.generic_property import (
    GenericParameterBlock,
)
from idaes.models.properties.modular_properties.base.generic_reaction import (
    GenericReactionParameterBlock,
)
from idaes.models.unit_models import (
    Feed,
    Mixer,
    Heater,
    StoichiometricReactor,
    Flash,
    Separator,
    Compressor,
    Product,
)
from idaes.models.unit_models.mixer import MomentumMixingType

if __package__:
    from . import custom, hooks
    from .custom.membrane import H2Membrane
else:
    import custom
    import hooks
    from custom.membrane import H2Membrane

HERE = Path(__file__).parent
WORKSPACE = yaml.safe_load((HERE / "flowsheet.yaml").read_text(encoding="utf-8"))


def build_model(with_membrane=True):
    """Build the reference with explicit IDAES classes and the workspace SI specs."""
    m = pyo.ConcreteModel()
    m.fs = f = FlowsheetBlock(dynamic=False)
    for name in ("gas", "hda_vle", "bt_vle", "bt_vapor", "bt_liquid"):
        setattr(f, name, GenericParameterBlock(**getattr(custom, name)))
    f.hda_rxn = GenericReactionParameterBlock(property_package=f.gas, **custom.hda_rxn)
    f.T_FEED = Feed(property_package=f.gas)
    inlets = ["toluene_feed", "H_FEED", "recycle"]
    if with_membrane:
        inlets.append("recovered")
    f.M101 = Mixer(
        property_package=f.gas,
        inlet_list=inlets,
        momentum_mixing_type=MomentumMixingType.equality,
    )
    f.H101 = Heater(property_package=f.gas)
    f.R101 = StoichiometricReactor(property_package=f.gas, reaction_package=f.hda_rxn)
    f.F101 = Flash(property_package=f.hda_vle, has_pressure_change=True)
    f.S101 = Separator(property_package=f.gas, outlet_list=["purge", "recycle"])
    f.C101 = Compressor(property_package=f.gas)
    if with_membrane:
        f.MEM101 = H2Membrane(property_package=f.gas)
        f.C102 = Compressor(property_package=f.gas)
    f.FUEL = Product(property_package=f.gas)
    f.F102 = Flash(property_package=f.bt_vle, has_pressure_change=True)
    f.BENZ = Product(property_package=f.bt_vapor)
    f.TOL_BOT = Product(property_package=f.bt_liquid)
    for name, arc in WORKSPACE["arcs"].items():
        if not with_membrane and name in ("a08", "a09", "a10", "a11"):
            continue
        setattr(
            f,
            name,
            Arc(
                source=f.find_component(arc["source"]),
                destination=f.find_component(arc["destination"]),
            ),
        )
    if not with_membrane:
        f.bypass = Arc(source=f.S101.purge, destination=f.FUEL.inlet)
    pyo.TransformationFactory("network.expand_arcs").apply_to(m)
    hooks.post_build(m)
    hooks.custom_constraints(m)
    for spec in WORKSPACE["specs"]:
        if not with_membrane and spec["target"].startswith(("C102.", "MEM101.")):
            continue
        var = f.find_component(spec["target"])
        if spec.get("op") == "set_bounds":
            var.setlb(spec["lb"])
            var.setub(spec["ub"])
        else:
            var.fix(spec["value"])
    return m


def solve(m, *, negative=False):
    """Preserve IPOPT multipliers and inspect the deliberately infeasible iterate."""
    solver = Ipopt()
    solver.config.writer_config.linear_presolve = False
    solver.config.solver_options.update(WORKSPACE["solver"]["options"])
    if negative:
        result = solver.solve(
            m, load_solutions=False, raise_exception_on_nonoptimal_result=False
        )
        result.solution_loader.load_vars()
        return result
    result = solver.solve(m)
    if result.solution_status != SolutionStatus.optimal:
        raise RuntimeError(str(result.termination_condition))
    return result


def initialize(m):
    """Seed, scale and close the process recycles."""
    hooks.custom_init(m)
    hooks.custom_scaling(m)
    solve(m)


def max_residual(m):
    """Largest scaled constraint violation, including inequalities."""
    return max(
        max(0, -c.lslack(), -c.uslack()) * get_scaling_factor(c, default=1)
        for c in m.component_data_objects(pyo.Constraint, active=True)
    )


def closure(m):
    """Independent battery-limit balances using original PR enthalpy expressions."""
    f = m.fs
    inputs = [f.T_FEED.properties[0], f.M101.H_FEED_state[0]]
    outputs = [u.properties[0] for u in (f.FUEL, f.BENZ, f.TOL_BOT)]

    def mass(state):
        return sum(
            value(state.flow_mol_comp[j] * state.params.get_component(j).mw)
            for j in state.component_list
        )

    def watts(state):
        return sum(
            value(state.flow_mol_phase[p] * Cubic.enth_mol_phase(state, p))
            for p in state.phase_list
        )

    mass_in = sum(map(mass, inputs))
    mass_error = mass_in - sum(map(mass, outputs))
    energy = [watts(b) for b in inputs] + [-watts(b) for b in outputs]
    energy.extend(
        value(unit.heat_duty[0]) for unit in (f.H101, f.F101, f.F102, f.MEM101)
    )
    energy.extend(value(unit.work_mechanical[0]) for unit in (f.C101, f.C102))
    return {
        "mass_kg_s": mass_error,
        "mass_relative": abs(mass_error) / mass_in,
        "energy_W": sum(energy),
        "energy_relative": abs(sum(energy)) / sum(x for x in energy if x > 0),
    }


def standalone_membrane():
    """A small mixed-gas stage for checking the custom unit in isolation."""
    m = pyo.ConcreteModel()
    m.fs = f = FlowsheetBlock(dynamic=False)
    f.gas = GenericParameterBlock(**custom.gas)
    f.MEM101 = b = H2Membrane(property_package=f.gas)
    for j, flow in {
        "hydrogen": 0.8,
        "methane": 0.75,
        "benzene": 0.03,
        "toluene": 0.004,
    }.items():
        b.inlet.flow_mol_comp[0, j].fix(flow)
    b.inlet.temperature.fix(320)
    b.inlet.pressure.fix(6e5)
    b.area.fix(10)
    b.permeate.pressure.fix(1e5)
    b.default_scaler().scale_model(b)
    return m


def verify_membrane():
    """Run the membrane initializer, solve and inspect the isolated stage."""
    m = standalone_membrane()
    b = m.fs.MEM101
    assert_units_consistent(m)
    dt = DiagnosticsToolbox(m)
    dt.assert_no_structural_warnings()
    b.default_initializer().initialize(b)
    solve(m)
    dt.assert_no_numerical_warnings()
    return {
        "dof": degrees_of_freedom(m),
        "permeate_h2_mol_s": value(b.permeate.flow_mol_comp[0, "hydrogen"]),
        "permeate_h2_fraction": value(b.permeate_state[0].mole_frac_comp["hydrogen"]),
        "heat_duty_W": value(b.heat_duty[0]),
        "max_component_error_mol_s": max(
            abs(
                value(
                    b.inlet.flow_mol_comp[0, j]
                    - b.permeate.flow_mol_comp[0, j]
                    - b.retentate.flow_mol_comp[0, j]
                )
            )
            for j in m.fs.gas.component_list
        ),
        "energy_error_W": abs(value(b.energy_balance[0].body)),
        "max_scaled_residual": max_residual(m),
    }


def performance(m):
    """Record product quality, production, fuel losses and the annual margin."""
    e = m.fs.ECON
    return {
        "benzene_mol_s": value(e.benzene_rate),
        "benzene_purity": value(e.purity),
        "h2_loss_mol_s": value(e.h2_loss),
        "annual_profit": value(e.annual_profit),
        "max_scaled_residual": max_residual(m),
    }


def act_one(m):
    """Solve both configurations against the same reactor hydrogen ratio."""
    assert_units_consistent(m)
    dt = DiagnosticsToolbox(m)
    dt.assert_no_structural_warnings()
    initialize(m)
    dt.assert_no_numerical_warnings()
    baseline = build_model(with_membrane=False)
    initialize(baseline)
    loss = value(baseline.fs.FUEL.inlet.flow_mol_comp[0, "hydrogen"])
    return {
        "dof": degrees_of_freedom(m),
        **performance(m),
        **closure(m),
        "bypass_h2_loss_mol_s": loss,
        "bypass_max_scaled_residual": max_residual(baseline),
        "h2_loss_reduction": 1 - value(m.fs.ECON.h2_loss) / loss,
    }


def act_two(m):
    """Reverse two specifications, then restore the simulation for optimization."""
    f = m.fs
    feed = f.T_FEED.flow_mol_comp[0, "toluene"]
    product = f.BENZ.inlet.flow_mol_comp[0, "benzene"]
    purge = f.S101.split_fraction[0, "purge"]
    methane = f.C101.control_volume.properties_out[0].mole_frac_comp["methane"]
    nominal_feed, nominal_purge = value(feed), value(purge)
    target = 1.2 * value(product)
    feed.unfix()
    uc, _, _, _ = DiagnosticsToolbox(m).get_dulmage_mendelsohn_partition()
    result = {
        "open_dof": degrees_of_freedom(m),
        "underconstrained_blocks": len(uc),
        "mixer_underconstrained": any(
            v.name.startswith("fs.M101.") for block in uc for v in block
        ),
    }
    product.fix(target)
    solve(m)
    result["rate_flip"] = {
        "dof": degrees_of_freedom(m),
        "target_mol_s": target,
        "toluene_mol_s": value(feed),
        **performance(m),
    }
    purge.unfix()
    methane.fix(0.45)
    solve(m)
    result["purge_flip"] = {
        "dof": degrees_of_freedom(m),
        "split": value(purge),
        "recycle_ch4": value(methane),
        "toluene_mol_s": value(feed),
        **performance(m),
    }
    product.unfix()
    methane.unfix()
    purge.fix(nominal_purge)
    feed.fix(nominal_feed)
    solve(m)
    return result


def enable_optimization(m):
    """Use the same six bounds, decisions and process limits as Studio."""
    f = m.fs
    opt = WORKSPACE["optimization"]
    m.dual = pyo.Suffix(direction=pyo.Suffix.IMPORT)
    for name in opt["decisions"]:
        f.find_component(name).unfix()
    for limit in opt["inequalities"]:
        target = f.find_component(limit["target"])
        bound = limit["value"] * pyo.units.get_units(target)
        if limit["name"] == "loss_max":
            f.loss_cap = pyo.Param(
                mutable=True,
                initialize=limit["value"],
                units=pyo.units.mol / pyo.units.s,
            )
            bound = f.loss_cap
        expression = target <= bound if limit["sense"] == "<=" else target >= bound
        setattr(f, limit["name"], pyo.Constraint(expr=expression))
    m.objective = pyo.Objective(
        expr=f.find_component(opt["objective"]["target"]), sense=pyo.maximize
    )


def _negative_case(m):
    """Prove a conservative lower bound independently of IPOPT termination.

    At steady state methane generation leaves in fuel. The retentate flow
    therefore exceeds methane generation. Dropping the low-side partial
    pressure upper-bounds H2 transport and gives a lower bound on fuel H2.
    """
    f = m.fs
    feed = value(f.T_FEED.flow_mol_comp[0, "toluene"])
    heater = f.H101.outlet.temperature[0]
    methane_min = feed * hooks.conversion(heater.lb)
    purge_min = (
        feed
        * (hooks.HYDROGEN_RATIO - hooks.conversion(heater.ub))
        * f.S101.split_fraction[0, "purge"].lb
    )
    p_max = value(f.T_FEED.pressure[0]) + f.F101.deltaP[0].ub
    capacity = f.MEM101.area.ub * value(f.MEM101.permeance["hydrogen"]) * p_max
    floor = purge_min / (1 + capacity / methane_min)
    f.loss_cap.set_value(0.04)
    result = solve(m, negative=True)
    return {
        "termination": result.termination_condition.name,
        "cap_mol_s": value(f.loss_cap),
        "proven_minimum_mol_s": floor,
        "minimum_violation_mol_s": floor - value(f.loss_cap),
        "last_iterate_loss_mol_s": value(f.ECON.h2_loss),
        "max_scaled_violation": max_residual(m),
    }


def act_three(m):
    """Check a shadow price and trace the local, warm-started Pareto curve."""
    enable_optimization(m)
    f = m.fs
    opt = WORKSPACE["optimization"]
    solve(m)
    result = {
        "dof": degrees_of_freedom(m),
        **performance(m),
        "decisions": {key: value(f.find_component(key)) for key in opt["decisions"]},
    }
    cap = value(f.loss_cap)
    # Pyomo reports the maximization multiplier in million USD per year per mol/s.
    dual = 1e6 * m.dual[f.loss_max]
    step = 1e-4
    samples = []
    for rhs in (cap - step, cap + step):
        f.loss_cap.set_value(rhs)
        solve(m)
        samples.append(value(hooks.objective(m)))
    fd = (samples[1] - samples[0]) / (2 * step)
    result["kkt"] = {
        "cap_mol_s": cap,
        "step_mol_s": step,
        "profit_minus": samples[0],
        "profit_plus": samples[1],
        "dual": dual,
        "centered_difference": fd,
        "relative_error": abs(dual - fd) / abs(fd),
    }
    curve = []
    for rhs in opt["studies"][0]["values"]:
        f.loss_cap.set_value(rhs)
        solve(m)
        curve.append({"cap_mol_s": rhs, **performance(m)})
    result["pareto"] = curve
    result["negative"] = _negative_case(m)
    return result


def run():
    """Execute the verified sequence and return the complete numerical record."""
    membrane = verify_membrane()
    m = build_model()
    return {
        "membrane": membrane,
        "act1": act_one(m),
        "act2": act_two(m),
        "act3": act_three(m),
    }


if __name__ == "__main__":
    results = run()
    path = HERE / "reference_results.json"
    path.write_text(
        json.dumps(results, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    print(f"Saved {path}")
