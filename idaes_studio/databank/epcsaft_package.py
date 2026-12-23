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
"""Build an IDAES property configuration from the ePC-SAFT Engine's bundled parameters."""

import copyreg
from math import comb

import epcsaft
from epcsaft.parameters import document_mapping
from epcsaft.idaes import PropertyExternalFunction
from epcsaft_pse import generic_property_configuration
from idaes.models.properties.modular_properties.pure import RPP5
from idaes.models.properties.modular_properties.state_definitions import FTPx, FcTP
from pyomo.core.expr.numeric_expr import ExternalFunctionExpression
from pyomo.core.expr.visitor import identify_components
from pyomo.environ import Constraint, ExternalFunction, Objective, value
from pyomo.environ import units as u

# Engine models are immutable native handles that Python cannot copy. A string
# from the reducer makes copies of a Pyomo model share the handle instead.
for _model in (epcsaft.Mixture, epcsaft.Pure):
    copyreg.pickle(_model, lambda model: "shared")


def _rename(value, names):
    """Replace component labels in an Engine parameter document, and nothing else."""
    if isinstance(value, list):
        return [_rename(v, names) for v in value]
    if not isinstance(value, dict):
        return value
    out = {}
    for key, v in value.items():
        if key in ("component_id", "component_id_a", "component_id_b"):
            v = names[v]
        elif key == "components" and all(isinstance(x, str) for x in v):
            v = [names[x] for x in v]
        out[key] = _rename(v, names)
    return out


def _ideal_gas(c):
    # The heat capacity polynomial cp/R in T becomes one in T - 298.15 K.
    a = [epcsaft.GAS_CONSTANT_J_PER_MOL_K * x for x in c["cp_ig"]]
    shifted = [
        sum(a[j] * comb(j, k) * 298.15 ** (j - k) for j in range(k, len(a)))
        for k in range(len(a))
    ]
    law = epcsaft.IdealPolynomial(shifted, 298.15, c["hf"], c["sf"])
    correlation = epcsaft.IdealCorrelation(law, 1e5)
    return [epcsaft.IdealInterval(*c["t_range"], True, True, correlation)]


def epcsaft_model(components, kij):
    """Load the named packet records and label them with the flowsheet's components."""
    ids = {k: c["packet_id"] for k, c in components.items()}
    selection = {}
    for c in components.values():
        selection.setdefault(c["packet"], []).append(c["packet_id"])
    source = epcsaft.Parameters.from_packets(
        epcsaft.installed_packet_root(),
        list(selection.items()),
        k_ij={(ids[i], ids[j]): v for (i, j), v in kij.items()},
    )
    document = _rename(document_mapping(source), {v: k for k, v in ids.items()})
    model = epcsaft.Pure if len(components) == 1 else epcsaft.Mixture
    return model(
        epcsaft.Parameters.from_mapping(document, components=list(components)),
        thermochemistry=epcsaft.ThermochemistryRecord(
            1e5, [_ideal_gas(c) for c in components.values()]
        ),
    )


def epcsaft_configuration(components, kij, phases, state, bounds):
    """Return the Engine's GenericParameterBlock options with phases Liq and Vap."""
    engine = {"Liq": "liquid", "Vap": "vapor"}
    config = generic_property_configuration(
        epcsaft_model(components, kij),
        state_definition={"FTPx": FTPx, "FcTP": FcTP}[state],
        phases=tuple(engine[p] for p in phases),
        temperature_ref=298.15,
        pressure_ref=1e5,
        state_bounds=bounds,
    )
    names = {v: k for k, v in engine.items()}

    def by_pair(values):
        return {tuple(names[p] for p in pair): v for pair, v in values.items()}

    config["phases"] = {names[p]: v for p, v in config["phases"].items()}
    if len(phases) == 2:
        config["phases_in_equilibrium"] = [
            tuple(names[p] for p in pair) for pair in config["phases_in_equilibrium"]
        ]
        config["phase_equilibrium_state"] = by_pair(config["phase_equilibrium_state"])
    for key, item in config["components"].items():
        c = components[key]
        parameters = item.setdefault("parameter_data", {})
        # IDAES uses the critical point and vapor pressure in starting estimates only.
        parameters.update(
            mw=(c["mw"], u.kg / u.mol), temperature_crit=(c["tc"], u.K)
        )
        if len(phases) == 2:
            item["phase_equilibrium_form"] = by_pair(item["phase_equilibrium_form"])
            if c["psat"]:
                item["pressure_sat_comp"] = RPP5
                parameters["pressure_crit"] = (c["pc"], u.Pa)
                parameters["pressure_sat_comp_coeff"] = {
                    k: (v, None if k == "A" else u.K) for k, v in c["psat"].items()
                }
    return config


def uses_engine(model):
    return any(
        isinstance(f, PropertyExternalFunction)
        for f in model.component_objects(ExternalFunction)
    )


def engine_failure(model, derivatives=False):
    """Return the error of the first Engine call that fails at the current values.

    Solver libraries replace a failed call by zero, so a solution can satisfy
    equations that have no value there.
    """
    if not uses_engine(model):
        return None
    checked = set()
    for row in model.component_data_objects((Constraint, Objective), active=True):
        for call in identify_components(row.expr, {ExternalFunctionExpression}):
            function = call._fcn
            if not isinstance(function, PropertyExternalFunction):
                continue
            args = tuple(value(arg, exception=False) for arg in call.args)
            if None in args or (id(function), args) in checked:
                continue
            checked.add((id(function), args))
            try:
                function.evaluate_fgh(args, fgh=int(derivatives))
            except RuntimeError as exc:
                return str(exc).splitlines()[0]
    return None


def check_solution(model):
    if failure := engine_failure(model):
        raise RuntimeError(
            f"The ePC-SAFT Engine cannot evaluate this solution. {failure}"
        )


def scale(model, **limits):
    """Scale an initialized model as Studio does.

    Without scaling, Ipopt can reject a solution of a liquid stream, where the
    trace of vapor is close to rounding error.
    """
    from idaes.core.scaling import AutoScaler
    from pyomo.contrib.pynumero.asl import AmplInterface

    scaler = AutoScaler(overwrite=False, **limits)
    scaler.scale_variables_by_magnitude(model)
    # The Jacobian ends the process if a property function fails.
    if (
        AmplInterface.available()
        and all(
            c.equality for c in model.component_data_objects(Constraint, active=True)
        )
        and engine_failure(model, derivatives=True) is None
    ):
        scaler.scale_constraints_by_jacobian_norm(model)
