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
"""Evaluate selection, correlation ranges and pair coverage before construction."""

from itertools import combinations

from . import store
from .contracts import (
    BIP_FIELDS,
    CUBIC,
    PURE,
    Applicability,
    BipCell,
    BipRow,
    PackageSpec,
    ValidationIssue,
    ValidationResult,
)
from .expand import correlations, default_bounds, type_id


def _applicability(method, data, phases):
    if not method.available:
        return "METHOD_UNAVAILABLE", "The required property library is not installed."
    if method.id == "iapws95":
        if list(data) != ["water"]:
            return "METHOD_NOT_APPLICABLE", "Choose water alone for IAPWS-95."
    elif method.id == "helmholtz":
        if len(data) != 1 or next(iter(data)) not in store.HELMHOLTZ_FLUIDS:
            return "METHOD_NOT_APPLICABLE", "Choose one supported pure fluid."
    elif not all(data.values()):
        return "METHOD_NOT_APPLICABLE", "Choose compounds with tabulated properties."
    elif method.id in CUBIC:
        if any(not {"tc", "pc", "omega"} <= d.keys() for d in data.values()):
            return (
                "METHOD_NOT_APPLICABLE",
                "Critical properties and acentric factors are required.",
            )
        if phases == "VL" and not all("psat" in d for d in data.values()):
            return (
                "METHOD_NOT_APPLICABLE",
                "Two-phase cubic packages require vapor-pressure data for every selected component. "
                "Use vapor-only or select compounds with vapor-pressure fits.",
            )
    elif phases != "V":
        if method.id == "uniquac" and any(
            store.liquid_data(d) and not {"r", "q"} <= d.get("uniquac", {}).keys()
            for d in data.values()
        ):
            return (
                "METHOD_NOT_APPLICABLE",
                "Liquid compounds need UNIQUAC size and surface parameters.",
            )
        liquid = [store.liquid_data(d) for d in data.values()]
        if not any(liquid) or (phases == "L" and not all(liquid)):
            return "NO_LIQUID_DATA", "Choose compounds with liquid properties."
    return None, None


def _interactions(spec, selected, issue):
    fields = BIP_FIELDS.get(spec.method, ())
    overrides = {r.pair: r.model_dump(exclude={"pair"}) for r in spec.bips}
    rows = []
    if not fields:
        return rows
    for pair in combinations(sorted(selected), 2):
        original = store.get_bip(spec.method, *pair) or {}
        changes = overrides.get(pair, {})
        if not original and not changes:
            issue(
                "warning",
                "MISSING_BIP",
                "No interaction data for this pair. Using default values.",
                pair,
            )
        cells = {}
        for field in fields:
            if field in changes:
                cell = BipCell(value=changes[field], origin="override")
            elif field in original:
                cell = BipCell(value=original[field], origin="databank")
            else:
                cell = BipCell(value=0.3 if field == "alpha" else 0, origin="default")
            cells[field] = cell
        rows.append(BipRow(pair=pair, source=original.get("source"), cells=cells))
    for pair, changes in overrides.items():
        if not set(pair).issubset(selected) or not 0 < changes.get("alpha", 0.3) <= 1:
            issue(
                "error",
                "INVALID_BIP",
                "Select a participating pair and use a nonrandomness factor above zero and at most one.",
                pair,
            )
    return rows


def validate_package(spec: PackageSpec) -> ValidationResult:
    spec = PackageSpec.model_validate(spec)
    issues = []

    def issue(severity, code, message, components=()):
        issues.append(
            ValidationIssue(
                severity=severity, code=code, message=message, components=components
            )
        )

    if spec.version is not None and spec.version != store.DATABANK_VERSION:
        issue(
            "warning",
            "VERSION_MISMATCH",
            "The installed property data differ from the saved version.",
        )
    spec = spec.model_copy(update={"version": store.DATABANK_VERSION})
    data = {k: store.compound_data(k) for k in spec.components}
    unknown = [k for k, d in data.items() if not d and k not in store.HELMHOLTZ_FLUIDS]
    if unknown:
        issue(
            "error", "UNKNOWN_COMPONENT", "One or more compounds are unknown.", unknown
        )
    methods = []
    for method in store.methods():
        if method.id in ("coolprop", "reaktoro", "epc_saft"):
            continue
        code, reason = _applicability(method, data, spec.phases)
        if method.id == spec.method == "srk" and not code:
            issue(
                "warning",
                "SRK_HESSIAN_WARNING",
                "Soave–Redlich–Kwong can encounter solver instability under exact second derivatives on some builds. "
                "Use limited-memory Hessian approximation or Peng–Robinson if initialization fails.",
            )
        methods.append(
            Applicability(id=method.id, applicable=reason is None, reason=reason)
        )
        if (
            method.id == spec.method
            and code
            and code != "NO_LIQUID_DATA"
            and not unknown
        ):
            issue("error", code, reason, spec.components)

    gas = []
    bounds = None
    rows = []
    if spec.method not in PURE and all(data.values()):
        cubic = spec.method in CUBIC
        if not cubic and spec.phases != "V":
            gas = [k for k, d in data.items() if not store.liquid_data(d)]
            if gas:
                issue(
                    "error" if spec.phases == "L" else "info",
                    "NO_LIQUID_DATA",
                    "Liquid properties are missing. These compounds can only enter the vapor phase.",
                    gas,
                )
            if spec.phases == "VL" and len(gas) == len(data):
                issue(
                    "error",
                    "NO_CONDENSABLE",
                    "Select at least one condensable compound.",
                    gas,
                )
        selected = set(data) - set(gas) if cubic or spec.phases != "V" else set()
        rows = _interactions(spec, selected, issue)
        bounds = default_bounds(spec)
        if spec.bounds:
            bounds = bounds.model_copy(update=spec.bounds.model_dump())
        low, _, high = bounds.temperature
        if (
            any(
                not lo <= nom <= hi or lo >= hi
                for lo, nom, hi in bounds.model_dump().values()
            )
            or low <= 0
            or bounds.pressure[0] <= 0
            or bounds.flow[0] < 0
            or bounds.flow[1] <= 0
        ):
            issue(
                "error",
                "RANGE_EMPTY",
                "Choose ordered bounds with positive temperature, pressure and nominal flow. The minimum flow may be zero.",
            )
        for key, d in data.items():
            if not cubic and key in selected and d["tc"]["value"] < high:
                issue(
                    "warning",
                    "SUPERCRITICAL_LIQUID",
                    "The upper temperature exceeds the critical temperature.",
                    [key],
                )
            if any(low < a or high > b for _, (a, b) in correlations(spec, d)):
                issue(
                    "warning",
                    "RANGE_OUTSIDE_VALIDITY",
                    "Temperature bounds extend beyond a correlation’s valid range.",
                    [key],
                )
    return ValidationResult(
        ok=not any(i.severity == "error" for i in issues),
        spec=spec,
        type_id=type_id(spec.method),
        config={"$databank": spec},
        issues=issues,
        gas_only=gas,
        bounds=bounds,
        bips=rows,
        methods=methods,
    )
