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
"""Kernel-side adapters for upstream steady-state examples."""

from contextlib import chdir
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory

from pyomo.environ import ConcreteModel


def already_initialized(m):
    """The upstream entry point builds and initializes in one call."""


def subcritical():
    from idaes.models_extra.power_generation.flowsheets.subcritical_power_plant import (
        subcritical_boiler,
    )

    # The upstream initializer writes a relative snapshot.
    with TemporaryDirectory() as tmp, chdir(tmp):
        return subcritical_boiler.main()


def full_plant():
    from unittest.mock import patch
    from idaes.models_extra.power_generation.flowsheets.supercritical_power_plant import (
        SCPC_full_plant as plant,
    )

    # The integrated example hard-codes MA27 on its final solve.
    m, solver = plant.import_steam_cycle()
    solve = solver.solve

    def solve_with_mumps(*args, **kwargs):
        solver.options["linear_solver"] = "mumps"
        return solve(*args, **kwargs)

    with patch.object(
        plant, "import_steam_cycle", return_value=(m, solver)
    ), patch.object(solver, "solve", solve_with_mumps):
        return plant.main()


def power(module, name):
    from idaes.core import FlowsheetBlock

    m = ConcreteModel()

    # These examples declare FlowsheetBlockData with a ProcessBlock container.
    # Keep their data class and expose a FlowsheetBlock to Studio.
    container = type(name, (getattr(import_module(module), name), FlowsheetBlock), {})
    m.fs = container(dynamic=False)
    options = {"linear_solver": "mumps"}
    if name not in ("GasTurbineFlowsheet", "SteamTurbineFlowsheet"):
        from idaes.core.util.scaling import calculate_scaling_factors

        calculate_scaling_factors(m)
        options["nlp_scaling_method"] = "user-scaling"
    # These initializers change fixed feeds and active equations. Their
    # native snapshots restore that structure before Studio restores values.
    from . import cache, catalog

    recipe = next(r for r in catalog.recipes() if r.build_kwargs.get("name") == name)
    root = cache.cache_dir(recipe.id)
    snapshot = root / "initialization.json.gz"
    cached = cache.metadata(recipe)
    if cached and snapshot.is_file():
        m.fs.initialize(load_from=str(snapshot), save_to=None, optarg=options)
    else:
        with TemporaryDirectory(dir=root if cached else None) as tmp, chdir(tmp):
            target = Path(tmp) / snapshot.name
            m.fs.initialize(load_from=None, save_to=str(target), optarg=options)
            if cached and cache.metadata(recipe) == cached:
                target.replace(snapshot)
    return m


def assisted_stages():
    from pyomo.environ import Var, assert_optimal_termination
    from watertap.flowsheets.oaro import oaro_multi as stages

    m = stages.build(number_of_stages=3)
    stages.set_operating_conditions(m)
    stages.initialize_system(m, 3, solvent_multiplier=0.5, solute_multiplier=0.7)
    # Optimize for 50% recovery before fixing the equipment design,
    # then return to the original simulation specifications at that design.
    simulation = m.clone()
    stages.optimize_set_up(m, number_of_stages=3, water_recovery=0.5)
    assert_optimal_termination(stages.solve(m, solver=stages.get_solver()))
    for v in simulation.component_data_objects(Var):
        v.set_value(m.find_component(v.name).value)
    return simulation


def low_rejection():
    from watertap.flowsheets.lsrro import lsrro

    m = lsrro.build(3, True, True, True, 10, 3.5e-6)
    lsrro.set_operating_conditions(m, Cin=70, Qin=0.001)
    return m


def nanofiltration(module):
    a = import_module(module)
    m = a.build()
    a.initialize(m, a.get_solver())
    # The isothermal ion package has no enthalpy terms. Scale the pump
    # from its hydraulic duty instead of a thermal energy balance.
    scale_pumps(m.fs.NF.pump)
    return m


def recirculation():
    from watertap.flowsheets.electrodialysis import (
        electrodialysis_1stack_conc_recirc as ed,
    )

    m = ed.build()
    m.fs.feed.properties.calculate_state(
        {
            ("flow_vol_phase", "Liq"): 5.2e-4,
            ("conc_mol_phase_comp", ("Liq", "Na_+")): 34.188,
            ("conc_mol_phase_comp", ("Liq", "Cl_-")): 34.188,
        },
        hold_state=True,
    )
    m.fs.EDstack.voltage_applied[0].fix(10)
    m.fs.recovery_vol_H2O.fix(0.7)
    ed._condition_base(m)
    ed.initialize_system(m)
    scale_pumps(m.fs.pump0, m.fs.pump1)
    return m


def leaching():
    from idaes.core import FlowsheetBlock
    from prommis.leaching.leach_flowsheet import CocurrentSlurryLeachingFlowsheet

    class LeachingFlowsheet(CocurrentSlurryLeachingFlowsheet, FlowsheetBlock):
        pass

    m = ConcreteModel()
    m.fs = LeachingFlowsheet(dynamic=False, has_holdup=True, number_of_tanks=1)
    m.fs.scale_model()
    m.fs.default_initializer().initialize(m.fs)
    return m


def vapor_compression():
    from watertap.flowsheets.mvc import mvc_single_stage as mvc
    from pyomo.environ import assert_optimal_termination

    m, result = mvc.main()
    assert_optimal_termination(result)
    # Hold the optimized equipment design for a steady-state simulation.
    m.fs.objective.deactivate()
    m.fs.evaporator.area.fix()
    m.fs.compressor.pressure_ratio.fix()
    m.fs.hx_distillate.area.fix()
    m.fs.hx_brine.area.fix()
    return m


def scale_reactions(m):
    """The control volume scaler compares coefficients numerically to zero."""
    from idaes.core import ReactionParameterBlock
    from pyomo.environ import Block, is_fixed, value

    for package in m.component_data_objects(Block):
        if isinstance(package, ReactionParameterBlock):
            coefficients = getattr(package, "rate_reaction_stoichiometry", {})
            # Equations already contain the original symbolic expressions.
            for key, coefficient in coefficients.items():
                if is_fixed(coefficient):
                    coefficients[key] = value(coefficient)


def scale_inputs(m):
    """Supply feed flow scales required by the heat exchanger scalers."""
    from idaes.core.scaling import AutoScaler

    AutoScaler(overwrite=False).scale_variables_by_magnitude(m)


def adsorption():
    from types import SimpleNamespace
    from idaes.models_extra.temperature_swing_adsorption import (
        fixed_bed_tsa0d_ui as tsa,
    )

    options = dict(
        adsorbent="zeolite_13x",
        number_of_beds=1,
        transformation_method="dae.collocation",
        transformation_scheme="lagrangeRadau",
        collocation_points=6,
    )
    return tsa.build(
        build_options={
            k: SimpleNamespace(category=tsa.unit_name, value=v)
            for k, v in options.items()
        }
    )


def desalination_train():
    from watertap.flowsheets.generic_desalination_train import generic_train as train

    m = train.build()
    train.initialize(m)
    fs = m.fs
    fs.Pretreatment.separator.component_removal_percent["X"].fix(50)
    fs.Pretreatment.separator.separation_cost["X"].fix(0.5)
    fs.Valorizer.separator.product_value["X"].fix(1)
    fs.Valorizer.separator.component_removal_percent["X"].fix(50)
    fs.Desal_1.desalter.water_recovery.fix(80)
    fs.Desal_2.desalter.water_recovery.fix(50)
    fs.Desal_2.desalter.recovery_cost.fix(0.01)
    fs.Desal_2.desalter.recovery_cost_offset.fix(35)
    fs.Desal_3.desalter.water_recovery.unfix()
    fs.Desal_3.desalter.brine_water_mass_percent.fix(80)
    train.solve(m)
    release_unused_transport_data(m)
    return m


def release_unused_transport_data(m):
    from idaes.core.util.model_statistics import unused_variables_set

    # The generic solutes have no diffusivity data or transport equations.
    for v in unused_variables_set(m):
        if v.fixed and v.value is None:
            v.unfix()


def initialize_digestion(m):
    from functools import partial
    from unittest.mock import patch
    from pyomo.environ import Var
    from watertap.flowsheets.full_water_resource_recovery_facility import BSM2

    # Start from WaterTAP's guesses, also when Initialize follows a solve. From the
    # washed-out state described below, the solve would end as infeasible.
    guesses = BSM2.build()
    for var in m.component_data_objects(Var):
        if not var.fixed and (guess := guesses.find_component(var.name)) is not None:
            var.set_value(guess.value, skip_validation=True)

    # Digester reaction rates are far below IPOPT's default push of 1e-2 off their
    # zero bounds, which makes the digester solve fail. WaterTAP ignores the failure,
    # and its next pass ends without the microbes that make methane.
    initializer = partial(
        BSM2.BlockTriangularizationInitializer,
        block_solver_options={"bound_push": 1e-8},
    )
    with patch.object(BSM2, "BlockTriangularizationInitializer", initializer):
        BSM2.initialize_system(m)
    scale_reactions(m)


def scale_pumps(*pumps):
    from idaes.core.scaling import AutoScaler

    for pump in pumps:
        pump.default_scaler = AutoScaler
        AutoScaler(overwrite=False).scale_variables_by_magnitude(pump)


def assisted_osmosis():
    from watertap.flowsheets.oaro import oaro

    m = oaro.build()
    oaro.set_operating_conditions(m)
    oaro.initialize_system(m)
    return m


def diafiltration():
    # The upstream entry point also opens four interactive report windows.
    import matplotlib

    matplotlib.use("Agg")
    from prommis.nanofiltration import diafiltration_flowsheet_two_salt as dia

    m, *figures = dia.main()
    for figure in figures:
        dia.plt.close(figure)
    return m


def scale_design(m):
    """Base the variable scales on the converged upstream design."""
    from idaes.core.scaling import AutoScaler

    AutoScaler(overwrite=True).scale_variables_by_magnitude(m)


def extraction():
    from prommis.solvent_extraction import mixer_settler_ex_flowsheet_steady as stages

    m = stages.model_buildup_and_set_inputs(5, 3)
    stages.initialize_steady_model(m)
    stages.solve_model(m)
    # PrOMMiS deletes temporary bypass arcs after initialization. Pyomo
    # ports retain weak references to them, which break model.clone().
    from pyomo.network import Port

    for port in m.component_data_objects(Port):
        for refs in (port._arcs, port._sources, port._dests):
            refs[:] = [
                ref
                for ref in refs
                if ref() is not None and ref().parent_block() is not None
            ]
    return m
