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
"""HDA property and reaction configurations for the workspace and reference."""

from copy import deepcopy

from pyomo.environ import ConstraintList, VarList
from pyomo.core.expr.numeric_expr import (
    DivisionExpression,
    ExternalFunctionExpression,
    UnaryFunctionExpression,
)
from pyomo.core.expr.visitor import ExpressionReplacementVisitor, identify_components
from idaes.models.properties.modular_properties.eos.ceos import Cubic
from pyomo.environ import units as u

from idaes.models.properties.modular_properties.examples import BT_PR, HC_PR
from idaes.models.properties.modular_properties.phase_equil import SmoothVLE
from idaes.models.properties.modular_properties.pure import NIST
from idaes.models.properties.modular_properties.state_definitions import FcTP

# NIST Chemistry WebBook, Antoine coefficients in bar and K (see README).
ANTOINE = {
    "benzene": (4.01814, 1203.835, -53.226),
    "toluene": (4.07827, 1343.943, -53.773),
}


class _PRDomains(ExpressionReplacementVisitor):
    """Expose the positive domain of PR logarithms to interval analysis.

    Cubic root external functions have unbounded intervals in Pyomo. Lift
    the reduced-volume denominator and logarithm arguments into bounded
    variables with exact defining equations. Keep the original PR kernels.
    """

    def __init__(self, state):
        super().__init__(
            remove_named_expressions=False, descend_into_named_expressions=False
        )
        self.state = state
        if state.component("pr_domain") is None:
            state.pr_domain = VarList(bounds=(1e-12, None), initialize=1)
            state.pr_definition = ConstraintList()

    def exitNode(self, node, data):
        expr = super().exitNode(node, data)
        if isinstance(expr, DivisionExpression):
            idx = 1
        elif isinstance(expr, UnaryFunctionExpression) and expr.getname() == "log":
            idx = 0
        else:
            return expr
        args = list(expr.args)
        terms = identify_components(args[idx], {ExternalFunctionExpression})
        if next(terms, None) is not None:
            aux = self.state.pr_domain.add()
            self.state.pr_definition.add(aux == args[idx])
            args[idx] = aux
            return expr.create_node_with_local_data(args)
        return expr


def _bounded(method):
    def property_expression(state, *args):
        return _PRDomains(state).walk_expression(method(state, *args))

    return staticmethod(property_expression)


class HdaPR(Cubic):
    """Peng–Robinson properties with explicit domain constraints."""

    enth_mol_phase = _bounded(Cubic.enth_mol_phase)
    entr_mol_phase = _bounded(Cubic.entr_mol_phase)
    log_fug_phase_comp_eq = _bounded(Cubic.log_fug_phase_comp_eq)
    log_fug_phase_comp_Tdew = _bounded(Cubic.log_fug_phase_comp_Tdew)
    log_fug_phase_comp_Tbub = _bounded(Cubic.log_fug_phase_comp_Tbub)


def _package(phases, light_gases=True):
    config = deepcopy(BT_PR.configuration)
    components = config["components"]
    components["benzene"]["elemental_composition"] = {"C": 6, "H": 6}
    components["toluene"]["elemental_composition"] = {"C": 7, "H": 8}
    for j, coeffs in ANTOINE.items():
        components[j]["pressure_sat_comp"] = NIST
        components[j]["parameter_data"]["pressure_sat_comp_coeff"] = dict(
            zip("ABC", coeffs)
        )
    if light_gases:
        for j in ("hydrogen", "methane"):
            components[j] = deepcopy(HC_PR.configuration["components"][j])
    # Use consistent atomic weights across the two sources for exact mass closure.
    for comp in components.values():
        elements = comp["elemental_composition"]
        comp["parameter_data"]["mw"] = (
            (12.011 * elements["C"] + 1.008 * elements["H"]) * 1e-3,
            u.kg / u.mol,
        )
    config["parameter_data"]["PR_kappa"] = {
        (i, j): 0 for i in components for j in components
    }
    config["phases"] = {p: config["phases"][p] for p in phases}
    for phase in config["phases"].values():
        phase["equation_of_state"] = HdaPR
    if len(phases) == 1:
        for key in (
            "phase_equilibrium_state",
            "phases_in_equilibrium",
            "bubble_dew_method",
        ):
            del config[key]
    else:
        config["phase_equilibrium_state"] = {("Vap", "Liq"): SmoothVLE}
    config["state_definition"] = FcTP
    config["state_bounds"] = {
        "temperature": (275, 350, 1300, u.K),
        "pressure": (2e4, 6e5, 2e6, u.Pa),
        "flow_mol_comp": (0, 1, 50, u.mol / u.s),
    }
    return config


gas = _package(["Vap"])
hda_vle = _package(["Vap", "Liq"])
bt_vle = _package(["Vap", "Liq"], False)
bt_vapor = _package(["Vap"], False)
bt_liquid = _package(["Liq"], False)
hda_rxn = {
    "base_units": gas["base_units"],
    "rate_reactions": {
        "HDA": {
            "stoichiometry": {
                ("Vap", "toluene"): -1,
                ("Vap", "hydrogen"): -1,
                ("Vap", "benzene"): 1,
                ("Vap", "methane"): 1,
            },
        }
    },
}
