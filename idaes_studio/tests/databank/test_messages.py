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
"""Keep engineering text aligned with the UI visible-text guard."""

import re

import pytest

from idaes_studio.databank import store, validate_package

BANNED = re.compile(
    r"\bMCP\b|\bJSON\b|\bAPI\b|\bschema\b|\bendpoint\b|\bpatch\b|\bop\b|fs\.|m\.dual|properties\[0|T_FEED|TOL_BOT|\ba0\d\b|idaes\.models|StoichiometricReactor|GenericParameterBlock|_unit\b"
)


@pytest.mark.unit
def test_messages(monkeypatch, fake_engine):
    info = store.info()
    strings = list(info.families)
    for m in info.methods:
        strings.extend([m.label, m.description, m.reason])
    monkeypatch.setattr(
        "idaes.models.properties.iapws95.iapws95_available", lambda: False
    )
    fluid = "1_1_1_2_tetrafluoroethane"
    lookup = store.compound_data
    monkeypatch.setattr(
        store, "compound_data", lambda k: None if k == fluid else lookup(k)
    )
    examples = [
        ("UNKNOWN_COMPONENT", "ideal", ["missing"], {}),
        ("METHOD_UNAVAILABLE", "iapws95", ["water"], {}),
        ("METHOD_NOT_APPLICABLE", "ideal", [fluid], {}),
        ("NO_LIQUID_DATA", "ideal", ["nitrogen"], dict(phases="L")),
        ("NO_CONDENSABLE", "nrtl", ["nitrogen"], {}),
        (
            "SUPERCRITICAL_LIQUID",
            "ideal",
            ["ethanol"],
            dict(bounds={"temperature": [290, 300, 600]}),
        ),
        (
            "RANGE_OUTSIDE_VALIDITY",
            "ideal",
            ["water"],
            dict(bounds={"temperature": [290, 300, 400]}),
        ),
        (
            "RANGE_EMPTY",
            "ideal",
            ["water"],
            dict(bounds={"temperature": [300, 300, 300]}),
        ),
        ("SRK_HESSIAN_WARNING", "srk", ["benzene", "toluene"], {}),
        ("MISSING_BIP", "srk", ["benzene", "toluene"], {}),
        (
            "INVALID_BIP",
            "nrtl",
            ["ethanol", "water"],
            dict(bips=[{"pair": ["water", "ethanol"], "alpha": 0}]),
        ),
        ("NO_EPCSAFT_PARAMETERS", "epc_saft", ["benzene", "acetone"], {}),
        ("SINGLE_COMPONENT_VL", "epc_saft", ["benzene"], {}),
        ("MISSING_BIP", "epc_saft", ["benzene", "toluene"], {}),
        (
            "SUPERCRITICAL_COMPONENT",
            "epc_saft",
            ["benzene", "toluene"],
            dict(bounds={"temperature": [300, 400, 700]}),
        ),
        ("VERSION_MISMATCH", "ideal", ["water"], dict(version="old")),
    ]
    for code, method, components, options in examples:
        result = validate_package(dict(method=method, components=components, **options))
        assert code in {i.code for i in result.issues}
        assert result.ok == (
            code
            in {
                "SUPERCRITICAL_LIQUID",
                "SUPERCRITICAL_COMPONENT",
                "RANGE_OUTSIDE_VALIDITY",
                "SRK_HESSIAN_WARNING",
                "MISSING_BIP",
                "VERSION_MISMATCH",
            }
        )
        strings.extend(i.message for i in result.issues)
        strings.extend(m.reason for m in result.methods)
    assert not [s for s in strings if s and BANNED.search(s)]
