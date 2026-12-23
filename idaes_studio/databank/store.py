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
"""Read-only lookup of pinned pure properties and binary interactions."""

import json
import os
from functools import cache
from importlib.util import find_spec
from pathlib import Path
from urllib.parse import quote

from . import epcsaft_store
from .contracts import (
    BIP_FIELDS,
    CompoundDetail,
    CompoundPage,
    CompoundSummary,
    DatabankInfo,
    Fluid,
    MethodInfo,
    PropertyValue,
    SourceInfo,
    method_states,
)

DATABANK_VERSION = "2026.12.0"
HELMHOLTZ_FLUIDS = {
    "water": "h2o",
    "carbon_dioxide": "co2",
    "ammonia": "nh3",
    "propane": "propane",
    "n_butane": "butane",
    "isobutane": "isobutane",
    "difluoromethane": "r32",
    "pentafluoroethane": "r125",
    "1_1_1_2_tetrafluoroethane": "r134a",
    "1_1_1_2_3_3_3_heptafluoropropane": "r227ea",
    "trans_1_3_3_3_tetrafluoropropene": "r1234ze",
}
_FLUID_NAMES = {
    "n_butane": "n-Butane",
    "1_1_1_2_tetrafluoroethane": "1,1,1,2-Tetrafluoroethane",
    "1_1_1_2_3_3_3_heptafluoropropane": "1,1,1,2,3,3,3-Heptafluoropropane",
    "trans_1_3_3_3_tetrafluoropropene": "trans-1,3,3,3-Tetrafluoropropene",
}
_METHODS = {
    "ideal": ("Ideal", "Ideal gas and ideal liquid mixtures."),
    "peng_robinson": (
        "Peng–Robinson",
        "Cubic equation of state for hydrocarbons and gases.",
    ),
    "srk": (
        "Soave–Redlich–Kwong",
        "Cubic equation of state for light hydrocarbons and gases.",
    ),
    "nrtl": ("NRTL", "Nonrandom two-liquid model for nonideal liquid mixtures."),
    "uniquac": (
        "UNIQUAC",
        "Activity coefficients from molecular size, shape and interactions.",
    ),
    "iapws95": ("IAPWS-95", "Water and steam properties."),
    "helmholtz": ("Helmholtz", "Reference equations of state for pure fluids."),
    "coolprop": ("CoolProp", "Thermophysical properties of fluids."),
    "reaktoro": ("Reaktoro", "Chemical equilibrium and speciation."),
    "epc_saft": ("ePC-SAFT", "Equation of state for nonpolar and associating fluids."),
}
_LABELS = {
    "mw": "Molar mass",
    "tc": "Critical temperature",
    "pc": "Critical pressure",
    "omega": "Acentric factor",
    "tb": "Normal boiling point",
    "hf_vap": "Gas formation enthalpy",
    "sf_vap": "Gas entropy",
    "hf_liq": "Liquid formation enthalpy",
    "sf_liq": "Liquid entropy",
    "hvap_298": "Enthalpy of vaporization at 298.15 K",
    "cp_ig": "Ideal gas heat capacity",
    "psat": "Vapor pressure",
    "cp_liq": "Liquid heat capacity",
    "dens_liq": "Liquid molar density",
    "uniquac": "UNIQUAC size and surface parameters",
}


@cache
def _load(directory):
    def read(name):
        return json.loads((directory / f"{name}.json").read_text(encoding="utf-8"))

    data = read("compounds")
    bips = read("bips")
    # The ePC-SAFT Engine supplies its own interactions.
    pairs = {
        (method, *item["pair"]): item
        for method in BIP_FIELDS
        if method != "epc_saft"
        for item in bips[method]
    }
    return data["compounds"], pairs, {**data["sources"], **bips["sources"]}


def _data():
    return _load(
        Path(
            os.environ.get("IDAES_STUDIO_DATABANK_DIR", Path(__file__).parent / "data")
        )
    )


def compound_data(key):
    return _data()[0].get(key)


def get_bip(method, i, j):
    if method == "epc_saft":
        return epcsaft_store.get_bip(i, j)
    return _data()[1].get((method, *sorted((i, j))))


def liquid_data(d):
    return (
        all(k in d for k in ("psat", "hf_liq", "sf_liq"))
        and d.get("cp_liq", {}).get("form") == "perrys_100"
        and d.get("dens_liq", {}).get("form") == "perrys_105"
    )


def _summary(key, d):
    return CompoundSummary(
        id=key,
        name=d["name"],
        formula=d["formula"],
        cas=d["cas"],
        family=d["family"],
        liquid_data=liquid_data(d),
        activity_data="uniquac" in d,
        helmholtz=key in HELMHOLTZ_FLUIDS,
        epc_saft_data=epcsaft_store.has_parameters(d),
    )


def search(q="", family="", limit=50, offset=0):
    q = q.strip().casefold()
    matches = [
        (key, d)
        for key, d in _data()[0].items()
        if (not family or d["family"] == family)
        and any(
            q in s.casefold()
            for s in (key, d["name"], d["formula"], d["cas"], *d["aliases"])
        )
    ]
    matches.sort(key=lambda item: item[1]["name"].casefold())
    return CompoundPage(
        total=len(matches),
        items=[_summary(k, d) for k, d in matches[offset : offset + min(limit, 200)]],
    )


def get_compound(key):
    d = compound_data(key)
    if d is None:
        return None
    properties = []
    for k, label in _LABELS.items():
        if k in d:
            v = d[k]
            properties.append(
                PropertyValue(
                    label=label,
                    value=v.get("value"),
                    units=v.get("units", ""),
                    source=v["source"],
                    t_range=v.get("t_range"),
                    derived="derivation" in v,
                )
            )
    return CompoundDetail(
        **_summary(key, d).model_dump(), aliases=d["aliases"], properties=properties
    )


def families():
    return sorted({d["family"] for d in _data()[0].values()})


def methods():
    from idaes.models.properties.general_helmholtz import helmholtz_available
    from idaes.models.properties.iapws95 import iapws95_available
    from idaes.models.properties.modular_properties.coolprop.coolprop_wrapper import (
        coolprop_available,
    )

    engine = epcsaft_store.capability()
    optional = {
        "coolprop": bool(coolprop_available),
        "reaktoro": find_spec("reaktoro") is not None,
    }
    installed = {
        "iapws95": iapws95_available(),
        "helmholtz": helmholtz_available(),
        "epc_saft": engine.installed,
        **optional,
    }
    result = []
    for key, (label, description) in _METHODS.items():
        available = installed.get(key, True)
        reason = None
        if key == "epc_saft":
            reason = engine.reason
        elif not available:
            reason = "Not installed"
        elif key in optional:
            reason = (
                "Detected; ready-made packages for this backend are not provided yet"
            )
        result.append(
            MethodInfo(
                id=key,
                label=label,
                description=description,
                available=available,
                selectable=reason is None,
                reason=reason,
                phases=["VL", "L", "V"],
                states=method_states(key),
                bip_fields=BIP_FIELDS.get(key, ()),
            )
        )
    return result


def info():
    compounds, _, sources = _data()
    refs = []
    for key, s in sources.items():
        url = (
            s.get("url")
            or f"https://github.com/{s['repo']}/blob/{s['commit']}/{quote(s['path'])}"
        )
        refs.append(SourceInfo(id=key, title=s["title"], license=s["license"], url=url))
    if epcsaft_store.capability().usable:
        for key, s in epcsaft_store.sources().items():
            refs.append(
                SourceInfo(id=key, title=s["title"], license=s["license"], url=s["url"])
            )
    fluids = [
        Fluid(
            id=k,
            name=compounds.get(k, {}).get("name")
            or _FLUID_NAMES.get(k, k.replace("_", " ").capitalize()),
        )
        for k in HELMHOLTZ_FLUIDS
    ]
    return DatabankInfo(
        version=DATABANK_VERSION,
        families=families(),
        methods=methods(),
        sources=refs,
        helmholtz_fluids=fluids,
    )
