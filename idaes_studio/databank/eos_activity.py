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
"""Liquid activity models with ideal vapor and pure-liquid reference properties."""

from idaes.models.properties.modular_properties.eos.ideal import Ideal
from pyomo.environ import Var, exp, log
from pyomo.environ import units as pyunits


def _activity_parameters(phase, model, fields):
    params = phase.parent_block()
    for field in fields:
        name = f"{model}_{field}"
        if not hasattr(params, name):
            values = params.config.parameter_data[name]
            units = pyunits.K if field == "b" else pyunits.dimensionless
            var = Var(list(values), initialize=values, units=units)
            params.add_component(name, var)
            var.fix()


def _activity_composition(b, p):
    return {i: b.mole_frac_phase_comp[p, i] for i in b.components_in_phase(p)}


def _activity_log(b, p, j, T, x=None):
    phase = b.params.get_phase(p)
    if not phase.is_liquid_phase():
        return 0
    if x is None:
        x = _activity_composition(b, p)
    return phase.config.equation_of_state._activity_terms(b.params, x, T, j)


def _activity_excess(b, p):
    phase = b.params.get_phase(p)
    x = _activity_composition(b, p)
    T = b.temperature
    # Omitting the component index requests d(gE/RT)/dT at fixed composition.
    derivative = phase.config.equation_of_state._activity_terms(b.params, x, T)
    return -Ideal.gas_constant(b) * T**2 * derivative


class _activity_base(Ideal):
    @staticmethod
    def act_coeff_phase_comp(b, p, j):
        return exp(_activity_log(b, p, j, b.temperature))

    act_coeff_phase_comp_true = act_coeff_phase_comp
    act_coeff_phase_comp_appr = act_coeff_phase_comp

    @staticmethod
    def act_phase_comp(b, p, j):
        return b.mole_frac_phase_comp[p, j] * exp(_activity_log(b, p, j, b.temperature))

    @staticmethod
    def fug_phase_comp(b, p, j):
        return Ideal.fug_phase_comp(b, p, j) * exp(
            _activity_log(b, p, j, b.temperature)
        )

    @staticmethod
    def fug_phase_comp_eq(b, p, j, pp):
        return Ideal.fug_phase_comp_eq(b, p, j, pp) * exp(
            _activity_log(b, p, j, b._teq[pp])
        )

    @staticmethod
    def log_fug_phase_comp(b, p, j):
        return Ideal.log_fug_phase_comp(b, p, j) + _activity_log(b, p, j, b.temperature)

    @staticmethod
    def log_fug_phase_comp_eq(b, p, j, pp):
        return Ideal.log_fug_phase_comp_eq(b, p, j, pp) + _activity_log(
            b, p, j, b._teq[pp]
        )

    @staticmethod
    def log_fug_phase_comp_Tbub(b, p, j, pp):
        x = {i: b.mole_frac_comp[i] for i in b.components_in_phase(p)}
        return Ideal.log_fug_phase_comp_Tbub(b, p, j, pp) + _activity_log(
            b, p, j, b.temperature_bubble[pp], x
        )

    @staticmethod
    def log_fug_phase_comp_Pbub(b, p, j, pp):
        x = {i: b.mole_frac_comp[i] for i in b.components_in_phase(p)}
        return Ideal.log_fug_phase_comp_Pbub(b, p, j, pp) + _activity_log(
            b, p, j, b.temperature, x
        )

    @staticmethod
    def log_fug_phase_comp_Tdew(b, p, j, pp):
        x = {i: b._mole_frac_tdew[pp[0], pp[1], i] for i in b.components_in_phase(p)}
        return Ideal.log_fug_phase_comp_Tdew(b, p, j, pp) + _activity_log(
            b, p, j, b.temperature_dew[pp], x
        )

    @staticmethod
    def log_fug_phase_comp_Pdew(b, p, j, pp):
        x = {i: b._mole_frac_pdew[pp[0], pp[1], i] for i in b.components_in_phase(p)}
        return Ideal.log_fug_phase_comp_Pdew(b, p, j, pp) + _activity_log(
            b, p, j, b.temperature, x
        )

    @staticmethod
    def enth_mol_phase(b, p):
        ideal = Ideal.enth_mol_phase(b, p)
        return (
            ideal + _activity_excess(b, p)
            if b.params.get_phase(p).is_liquid_phase()
            else ideal
        )

    @staticmethod
    def entr_mol_phase(b, p):
        ideal = Ideal.entr_mol_phase(b, p)
        if not b.params.get_phase(p).is_liquid_phase():
            return ideal
        x = _activity_composition(b, p)
        ge_rt = sum(x[i] * _activity_log(b, p, i, b.temperature, x) for i in x)
        return (
            ideal
            + _activity_excess(b, p) / b.temperature
            - Ideal.gas_constant(b) * ge_rt
        )


class NRTL(_activity_base):
    """NRTL phase totals include excess H and S. Partial molar H and S stay ideal."""

    @staticmethod
    def build_parameters(b):
        _activity_parameters(b, "NRTL", ("alpha", "a", "b"))

    @staticmethod
    def _activity_terms(params, x, T, i=None):
        alpha = params.NRTL_alpha
        b = params.NRTL_b
        tau = {(k, j): params.NRTL_a[k, j] + b[k, j] / T for k in x for j in x}
        G = {kj: exp(-alpha[kj] * t) for kj, t in tau.items()}
        denom = {j: sum(x[k] * G[k, j] for k in x) for j in x}
        mean = {j: sum(x[k] * G[k, j] * tau[k, j] for k in x) / denom[j] for j in x}
        if i is not None:
            return mean[i] + sum(
                x[j] * G[i, j] / denom[j] * (tau[i, j] - mean[j]) for j in x
            )
        # Quotient rule for each local average of tau.
        return sum(
            x[j]
            * x[k]
            * G[k, j]
            / denom[j]
            * (-b[k, j] / T**2)
            * (1 - alpha[k, j] * (tau[k, j] - mean[j]))
            for j in x
            for k in x
        )


class UNIQUAC(_activity_base):
    """UNIQUAC phase totals include excess H and S. Partial molar H and S stay ideal."""

    @staticmethod
    def build_parameters(b):
        _activity_parameters(b, "UNIQUAC", ("r", "q", "a", "b"))

    @staticmethod
    def _activity_terms(params, x, T, i=None):
        r, q, b = params.UNIQUAC_r, params.UNIQUAC_q, params.UNIQUAC_b
        sq = sum(q[j] * x[j] for j in x)
        theta = {j: q[j] * x[j] / sq for j in x}
        tau = {(k, j): exp(-params.UNIQUAC_a[k, j] - b[k, j] / T) for k in x for j in x}
        denom = {j: sum(theta[k] * tau[k, j] for k in x) for j in x}
        if i is None:
            return -sum(
                q[j] * x[j] * theta[k] * tau[k, j] * b[k, j] / (T**2 * denom[j])
                for j in x
                for k in x
            )
        sr = sum(r[j] * x[j] for j in x)
        ell = {j: 5 * (r[j] - q[j]) - (r[j] - 1) for j in x}
        combinatorial = (
            log(r[i] / sr)
            + 5 * q[i] * log(q[i] * sr / (r[i] * sq))
            + ell[i]
            - r[i] / sr * sum(x[j] * ell[j] for j in x)
        )
        residual = q[i] * (
            1 - log(denom[i]) - sum(theta[j] * tau[i, j] / denom[j] for j in x)
        )
        return combinatorial + residual
