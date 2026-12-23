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
"""Unit tests for fixed-input limit helpers and unit normalization."""

import pytest

from idaes_studio.limits import (
    fixed_limit_violation,
    format_limit_unit,
    format_limit_warning,
)


@pytest.mark.unit
@pytest.mark.parametrize(
    "raw,expected",
    [
        (None, ""),
        ("", ""),
        ("   ", ""),
        ("None", ""),
        (" None ", ""),
        ("dimensionless", ""),
        (" dimensionless ", ""),
        ("1", ""),
        (" 1 ", ""),
        ("kg/m/s**2", " Pa"),
        ("kg / m / s**2", " Pa"),
        ("kg/(m*s**2)", " Pa"),
        ("kg / (m * s**2)", " Pa"),
        ("kg*m**2/s**3", " W"),
        ("kg * m**2 / s**3", " W"),
        ("kg*m**2/mol/s**2", " J/mol"),
        ("kg*m**2/(mol*s**2)", " J/mol"),
        ("kg * m**2 / (mol * s**2)", " J/mol"),
        ("kg*m**2/s**2/kg", " J/kg"),
        ("m**2/s**2", " J/kg"),
        ("m**2 / s**2", " J/kg"),
        ("m**3/s", " m³/s"),
        ("m ** 3 / s", " m³/s"),
        ("kg/m**3", " kg/m³"),
        ("m**2", " m²"),
        ("N*m", " N·m"),
        ("kPa", " kPa"),
        ("Pa", " Pa"),
        ("W", " W"),
        ("J/mol", " J/mol"),
        ("J/kg", " J/kg"),
        ("mol/s", " mol/s"),
        ("K", " K"),
    ],
)
def test_format_limit_unit(raw, expected):
    assert format_limit_unit(raw) == expected


@pytest.mark.unit
def test_format_limit_warning_uses_normalized_units():
    v = fixed_limit_violation(12.5, 0.0, 10.0)
    assert v is not None
    assert (
        format_limit_warning("fs.flow", v, "m**3/s")
        == "fs.flow is fixed at 12.5 m³/s, above its upper limit of 10 m³/s."
    )
    assert (
        format_limit_warning("fs.p", v, "kg/(m*s**2)")
        == "fs.p is fixed at 12.5 Pa, above its upper limit of 10 Pa."
    )
    assert (
        format_limit_warning("fs.ratio", v, "1")
        == "fs.ratio is fixed at 12.5, above its upper limit of 10."
    )
