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
"""Independent thermodynamic identities and binary equilibrium references."""

import numpy as np
import pyomo.environ as pyo
import pytest
from idaes.models.properties.modular_properties.base.generic_property import (
    GenericParameterBlock,
)
from idaes.models.properties.modular_properties.eos.ideal import Ideal
from pyomo.util.check_units import assert_units_consistent
from scipy.constants import R
from scipy.optimize import brentq

from idaes_studio.databank import materialize_config, store

PAIR = ["ethanol", "water"]


def state(method, components=PAIR, bips=()):
    # Bubble tests use Psat and activities only, never the liquid density fit.
    m = pyo.ConcreteModel()
    m.params = GenericParameterBlock(
        **materialize_config(
            dict(
                method=method,
                components=components,
                bips=list(bips),
                bounds={"temperature": [290, 320, 375]},
            )
        )
    )
    m.props = m.params.build_state_block([0], defined_state=True)
    return m


def reference(method, x, T, a_ij=0, a_ji=0):
    pair = store.get_bip(method, *PAIR)
    b = np.array([[0, pair["b_ij"]], [pair["b_ji"], 0]])
    tau = np.array([[0, a_ij], [a_ji, 0]]) + b / T
    if method == "nrtl":
        g = np.exp(-pair["alpha"] * tau)
        avg = (x @ (tau * g)) / (x @ g)
        return avg + (g * (tau - avg)) @ (x / (x @ g))
    r, q = np.array(
        [[store.compound_data(k)["uniquac"][v] for k in PAIR] for v in ("r", "q")]
    )
    phi = r * x / (r @ x)
    theta = q * x / (q @ x)
    # Equivalent volume/surface-fraction expression, away from pure limits.
    comb = (
        np.log(phi / x) + 1 - phi / x - 5 * q * (np.log(phi / theta) + 1 - phi / theta)
    )
    interaction = np.exp(-tau)
    sums = theta @ interaction
    return comb + q * (1 - np.log(sums) - interaction @ (theta / sums))


@pytest.mark.unit
@pytest.mark.parametrize("method", ["nrtl", "uniquac"])
def test_activity_identities(method):
    m = state(method)
    s = m.props[0]
    eos = m.params.Liq.config.equation_of_state
    h = s.enth_mol_phase["Liq"] - Ideal.enth_mol_phase(s, "Liq")
    entropy = s.entr_mol_phase["Liq"] - Ideal.entr_mol_phase(s, "Liq")
    gamma = [eos.act_coeff_phase_comp(s, "Liq", k) for k in PAIR]

    def ln_gamma(y):
        for k, x in zip(PAIR, [y, 1 - y]):
            s.mole_frac_phase_comp["Liq", k].set_value(x, skip_validation=True)
        return np.log([pyo.value(g) for g in gamma])

    assert_units_consistent(m)
    errors = []
    for T in (298.15, 320, 351.3):
        s.temperature.set_value(T)
        for y in (0.05, 0.35, 0.6, 0.95):
            x = np.array([y, 1 - y])
            dx = 1e-5
            gd = abs(x @ (ln_gamma(y + dx) - ln_gamma(y - dx)) / (2 * dx))
            log_error = max(abs(ln_gamma(y) - reference(method, x, T)))
            dt = 0.001
            he = (
                -R
                * T**2
                * (x @ (reference(method, x, T + dt) - reference(method, x, T - dt)))
                / (2 * dt)
            )
            h_error = abs(pyo.value(h) / he - 1)
            assert pyo.value(entropy) == pytest.approx(
                he / T - R * x @ reference(method, x, T), rel=1e-6, abs=1e-8
            )
            errors.append((log_error, gd, h_error))
        assert ln_gamma(0)[1] == pytest.approx(0, abs=1e-12)
        assert ln_gamma(1)[0] == pytest.approx(0, abs=1e-12)
        if method == "nrtl":
            pair = store.get_bip(method, *PAIR)
            t12, t21 = pair["b_ij"] / T, pair["b_ji"] / T
            assert ln_gamma(0)[0] == pytest.approx(
                t21 + t12 * np.exp(-pair["alpha"] * t12), abs=1e-12
            )
    maxima = np.max(errors, axis=0)
    print("ACTIVITY", method, *maxima)
    assert np.all(maxima < [1e-10, 1e-8, 1e-6])


@pytest.mark.component
@pytest.mark.parametrize("method", ["ideal", "nrtl", "uniquac"])
def test_bubble_point(method):
    components = PAIR if method != "ideal" else ["benzene", "toluene"]
    m = state(method, components)
    s = m.props[0]
    fugacity = [s.fug_phase_comp["Liq", k] for k in components]

    def bubble(y):
        for k, x in zip(components, [y, 1 - y]):
            s.mole_frac_phase_comp["Liq", k].set_value(x)

        def residual(T):
            s.temperature.set_value(T)
            return sum(pyo.value(f) for f in fugacity) - 101325

        return brentq(residual, 345, 375)

    if method == "ideal":
        T = bubble(0.5)
        print("TBUB", T)
        assert T == pytest.approx(365.4, abs=1)
    else:

        def split(y):
            bubble(y)
            return pyo.value(fugacity[0]) / 101325 - y

        x = brentq(split, 0.65, 0.98)
        T = bubble(x)
        print("AZEOTROPE", method, T, x)
        assert T == pytest.approx(351.3, abs=1)
        assert x == pytest.approx(0.89, abs=0.04)


@pytest.mark.component
@pytest.mark.parametrize("method", ["nrtl", "uniquac"])
def test_bubble_dew_compositions(method):
    m = state(method)
    s = m.props[0]
    eos = m.params.Liq.config.equation_of_state
    pp = ("Vap", "Liq")
    s.temperature.set_value(310)
    s.temperature_bubble[pp].set_value(320)
    s.temperature_dew[pp].set_value(330)
    s.pressure_bubble[pp].set_value(1e5)
    s.pressure_dew[pp].set_value(1e5)
    for j, y, z, w in zip(PAIR, [0.3, 0.7], [0.4, 0.6], [0.6, 0.4]):
        s.mole_frac_comp[j].set_value(y)
        s.log_mole_frac_comp[j].set_value(np.log(y))
        s._mole_frac_tdew[pp, j].set_value(z)
        s.log_mole_frac_tdew[pp, j].set_value(np.log(z))
        s._mole_frac_pdew[pp, j].set_value(w)
        s.log_mole_frac_pdew[pp, j].set_value(np.log(w))
    for suffix, x, T in (
        ("Tbub", 0.3, 320),
        ("Pbub", 0.3, 310),
        ("Tdew", 0.4, 330),
        ("Pdew", 0.6, 310),
    ):
        hook = "log_fug_phase_comp_" + suffix
        args = (s, "Liq", "ethanol", pp)
        excess = getattr(eos, hook)(*args) - getattr(Ideal, hook)(*args)
        assert pyo.value(excess) == pytest.approx(
            reference(method, np.array([x, 1 - x]), T)[0], abs=1e-10
        )


@pytest.mark.unit
@pytest.mark.parametrize("method", ["nrtl", "uniquac"])
def test_nonzero_activity_offsets(method):
    offsets = dict(a_ij=0.45, a_ji=-0.23)
    m = state(method, bips=[dict(pair=PAIR, **offsets)])
    s = m.props[0]
    eos = m.params.Liq.config.equation_of_state
    T, dt = 320, 0.001
    x = np.array([0.35, 0.65])
    s.temperature.set_value(T)
    for k, fraction in zip(PAIR, x):
        s.mole_frac_phase_comp["Liq", k].set_value(fraction)
    logs = np.log([pyo.value(eos.act_coeff_phase_comp(s, "Liq", k)) for k in PAIR])
    h = pyo.value(s.enth_mol_phase["Liq"] - Ideal.enth_mol_phase(s, "Liq"))
    log_error = max(abs(logs - reference(method, x, T, **offsets)))
    derivative = (
        reference(method, x, T + dt, **offsets)
        - reference(method, x, T - dt, **offsets)
    ) / (2 * dt)
    h_error = abs(h / (-R * T**2 * (x @ derivative)) - 1)
    print("OFFSETS", method, log_error, h_error)
    assert log_error < 1e-10
    assert h_error < 1e-6
