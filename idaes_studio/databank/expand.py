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
"""Build one symbolic configuration for both IDAES and standalone Python."""

from dataclasses import dataclass
from typing import Literal

from . import epcsaft_store, store
from .contracts import CUBIC, EOS, PURE, Bounds, PackageSpec

M = "idaes.models.properties.modular_properties"
H = "idaes.models.properties.general_helmholtz"
PP = ("Vap", "Liq")


@dataclass(frozen=True)
class Ref:
    ref: str


@dataclass(frozen=True)
class Units:
    expr: str


@dataclass(frozen=True)
class Inline:
    name: Literal["NRTL", "UNIQUAC"]


@dataclass(frozen=True)
class Call:
    """Build the configuration with epcsaft_package.epcsaft_configuration."""

    kwargs: dict


@dataclass(frozen=True)
class Expanded:
    type_id: str
    tree: dict | Call


def type_id(method):
    if method == "iapws95":
        return "idaes.models.properties.iapws95:Iapws95ParameterBlock"
    if method == "helmholtz":
        return H + ":HelmholtzParameterBlock"
    return M + ".base.generic_property:GenericParameterBlock"


def correlations(spec, d):
    yield "cp_ig", d["cp_ig"]["t_range"]
    if spec.method not in EOS and spec.phases != "V" and store.liquid_data(d):
        for name in ("psat", "cp_liq", "dens_liq"):
            yield name, d[name]["t_range"]


def default_bounds(spec):
    data = [store.compound_data(key) for key in spec.components]
    ranges = [r for d in data for r in correlations(spec, d)]
    lo = max(a for _, (a, _) in ranges)
    hi = min(b for name, (_, b) in ranges if name != "dens_liq")
    if spec.method == "epc_saft" and spec.phases == "VL":
        ceiling = min(d["tc"]["value"] for d in data) - 1.0
        # Validation reports a compound without a two-phase range.
        if ceiling > lo:
            hi = min(hi, ceiling)
    if spec.method not in EOS and spec.phases != "V":
        # IDAES shares these bounds with bubble, dew and equilibrium temperatures.
        liquids = [d for d in data if store.liquid_data(d)]
        boiling = [d["tb"]["value"] for d in liquids if "tb" in d]
        if boiling:
            ceiling = min(
                min(d["cp_ig"]["t_range"][1] for d in data),
                min(d["tc"]["value"] for d in liquids) - 1.0,
            )
            hi = max(hi, min(max(boiling) + 50.0, ceiling))
    return Bounds(
        temperature=(lo, max(lo, min(300, hi)), hi),
        pressure=(5e4, 1e5, 1e7 if spec.method in EOS else 1e6),
        flow=(0, 100, 1000),
    )


def _state_bounds(spec, bounds):
    flow = {"FcTP": "flow_mol_comp", "FpcTP": "flow_mol_phase_comp"}.get(
        spec.state, "flow_mol"
    )
    result = {
        flow: (*bounds.flow, Units("mol/s")),
        "pressure": (*bounds.pressure, Units("Pa")),
        "temperature": (*bounds.temperature, Units("K")),
    }
    if spec.state == "FPhx":
        from idaes.core.util.constants import Constants
        from pyomo.environ import value

        def enthalpy(d, T):
            return d["hf_vap"]["value"] + value(Constants.gas_constant) * sum(
                a * (T**k - 298.15**k) / k for k, a in enumerate(d["cp_ig"]["a"], 1)
            )

        values = [
            enthalpy(store.compound_data(key), T)
            for key in spec.components
            for T in bounds.temperature
        ]
        if spec.phases != "V":
            for key in spec.components:
                d = store.compound_data(key)
                if store.liquid_data(d):
                    # Perry heat capacities are per kmol.
                    values.extend(
                        d["hf_liq"]["value"]
                        + sum(
                            c * (T**k - 298.15**k) / k
                            for k, c in enumerate(d["cp_liq"]["c"], 1)
                        )
                        / 1000.0
                        for T in bounds.temperature
                    )
        lo, hi = min(values), max(values)
        pad = max(0.05 * (hi - lo), 5000.0)
        result["enth_mol"] = (
            lo - pad,
            sum(values) / len(values),
            hi + pad,
            Units("J/mol"),
        )
    return result


def _component(spec, d):
    rpp = Ref(M + ".pure:RPP5")
    perry = Ref(M + ".pure:Perrys")

    def scalar(k):
        return d[k]["value"], Units(d[k]["units"])

    params = {
        "mw": scalar("mw"),
        "temperature_crit": scalar("tc"),
        "pressure_crit": scalar("pc"),
        "omega": scalar("omega"),
        "enth_mol_form_vap_comp_ref": scalar("hf_vap"),
        "entr_mol_form_vap_comp_ref": scalar("sf_vap"),
        "cp_mol_ig_comp_coeff": {
            f"a{i}": (a, Units(f"K**-{i}") if i else None)
            for i, a in enumerate(d["cp_ig"]["a"])
        },
    }
    c = {
        "type": Ref("idaes.core:Component"),
        "enth_mol_ig_comp": rpp,
        "entr_mol_ig_comp": rpp,
        "parameter_data": params,
    }
    cubic = spec.method in CUBIC
    liquid = store.liquid_data(d) and spec.phases != "V"
    if cubic or liquid:
        if spec.phases == "VL":
            form = "fugacity" if spec.method == "ideal" else "log_fugacity"
            c["phase_equilibrium_form"] = {PP: Ref(M + ".phase_equil.forms:" + form)}
        if "psat" in d:
            c["pressure_sat_comp"] = rpp
            params["pressure_sat_comp_coeff"] = {
                k: (d["psat"][k], None if k == "A" else Units("K")) for k in "ABC"
            }
    else:
        c["valid_phase_types"] = Ref("idaes.core:PhaseType.vaporPhase")
    if liquid and not cubic:
        c.update(
            dens_mol_liq_comp=perry, enth_mol_liq_comp=perry, entr_mol_liq_comp=perry
        )
        params.update(
            enth_mol_form_liq_comp_ref=scalar("hf_liq"),
            entr_mol_form_liq_comp_ref=scalar("sf_liq"),
            cp_mol_liq_comp_coeff={
                str(k): (v, Units(f"J/kmol/K**{k}"))
                for k, v in enumerate(d["cp_liq"]["c"], 1)
            },
            dens_mol_liq_comp_coeff={
                "eqn_type": 1,
                **{
                    str(k): (v, u)
                    for k, (v, u) in enumerate(
                        zip(
                            d["dens_liq"]["c"],
                            (Units("kmol/m**3"), None, Units("K"), None),
                        ),
                        1,
                    )
                },
            },
        )
    return c


def _parameters(result):
    spec = result.spec
    if spec.method == "ideal" or (spec.phases == "V" and spec.method not in CUBIC):
        return {}
    keys = [k for k in spec.components if k not in result.gas_only]
    pairs = {(i, j): 0.0 for i in keys for j in keys}
    if spec.method in CUBIC:
        for row in result.bips:
            i, j = row.pair
            pairs[i, j] = pairs[j, i] = row.cells["kij"].value
        return {("PR" if spec.method == "peng_robinson" else "SRK") + "_kappa": pairs}
    model = spec.method.upper()
    params = {model + "_a": pairs.copy(), model + "_b": pairs.copy()}
    if model == "NRTL":
        params["NRTL_alpha"] = pairs.copy()
    else:
        for field in ("r", "q"):
            params["UNIQUAC_" + field] = {
                k: store.compound_data(k)["uniquac"][field] for k in keys
            }
    for row in result.bips:
        i, j = row.pair
        for field in ("a", "b"):
            matrix = params[model + "_" + field]
            matrix[i, j] = row.cells[field + "_ij"].value
            matrix[j, i] = row.cells[field + "_ji"].value
        if model == "NRTL":
            params["NRTL_alpha"][i, j] = params["NRTL_alpha"][j, i] = row.cells[
                "alpha"
            ].value
    return params


def expand(spec: PackageSpec) -> Expanded:
    from .validate import validate_package

    result = validate_package(spec)
    if not result.ok:
        raise ValueError(
            " ".join(i.message for i in result.issues if i.severity == "error")
        )
    spec = result.spec
    if spec.method in PURE:
        phase = {"VL": "MIX", "V": "G", "L": "L"}[spec.phases]
        tree = {
            "phase_presentation": Ref(H + ":PhaseType." + phase),
            "state_vars": Ref(H + ":StateVars." + spec.state.upper()),
        }
        if spec.method == "helmholtz":
            tree.update(
                pure_component=store.HELMHOLTZ_FLUIDS[spec.components[0]],
                amount_basis=Ref(H + ":AmountBasis.MOLE"),
            )
        return Expanded(result.type_id, tree)

    if spec.method == "epc_saft":
        bounds = _state_bounds(spec, result.bounds)
        return Expanded(
            result.type_id, Call(epcsaft_store.package(spec, result.bips, bounds))
        )

    cubic = spec.method in CUBIC
    phases = {}
    for key, cls in (("Liq", "LiquidPhase"), ("Vap", "VaporPhase")):
        if key[0] not in spec.phases:
            continue
        phase = {
            "type": Ref("idaes.core:" + cls),
            "equation_of_state": Ref(M + ".eos.ideal:Ideal"),
        }
        if cubic:
            kind = "PR" if spec.method == "peng_robinson" else "SRK"
            phase.update(
                equation_of_state=Ref(M + ".eos.ceos:Cubic"),
                equation_of_state_options={
                    "type": Ref(M + ".eos.ceos:CubicType." + kind)
                },
            )
        elif key == "Liq" and spec.method != "ideal":
            phase["equation_of_state"] = Inline(spec.method.upper())
        phases[key] = phase
    tree = {
        "components": {
            k: _component(spec, store.compound_data(k)) for k in spec.components
        },
        "phases": phases,
        "base_units": {
            k: Units(v)
            for k, v in zip(
                ("time", "length", "mass", "amount", "temperature"),
                ("s", "m", "kg", "mol", "K"),
            )
        },
        "pressure_ref": (1e5, Units("Pa")),
        "temperature_ref": (298.15, Units("K")),
        "state_definition": Ref(M + ".state_definitions:" + spec.state),
        "state_bounds": _state_bounds(spec, result.bounds),
        "parameter_data": _parameters(result),
    }
    if spec.phases == "VL":
        vle = "CubicComplementarityVLE" if cubic else "SmoothVLE"
        bubble = "IdealBubbleDew" if spec.method == "ideal" else "LogBubbleDew"
        tree.update(
            phases_in_equilibrium=[PP],
            phase_equilibrium_state={PP: Ref(M + ".phase_equil:" + vle)},
            bubble_dew_method=Ref(M + ".phase_equil.bubble_dew:" + bubble),
        )
    return Expanded(result.type_id, tree)


def materialize_config(spec_dict):
    from ..workspace.resolver import resolve_ref
    from ..workspace.units_parse import parse_units
    from . import eos_activity

    def visit(v):
        if isinstance(v, Ref):
            return resolve_ref(v.ref)
        if isinstance(v, Units):
            return parse_units(v.expr)
        if isinstance(v, Call):
            from .epcsaft_package import epcsaft_configuration

            return epcsaft_configuration(**visit(v.kwargs))
        if isinstance(v, Inline):
            return getattr(eos_activity, v.name)
        if isinstance(v, dict):
            return {visit(k): visit(x) for k, x in v.items()}
        if isinstance(v, (tuple, list)):
            return type(v)(map(visit, v))
        return v

    return visit(expand(PackageSpec.model_validate(spec_dict)).tree)
