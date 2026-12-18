"""Map source identities and explicit interaction data to Studio's databank."""

from itertools import combinations
from math import isfinite

from idaes_studio.databank import store
from idaes_studio.databank.validate import validate_package
from .reader import field


def resolve(name, cas):
    matches = []
    page = store.search(cas or name, limit=200)
    for row in page.items:
        aliases = [row.name, row.id, *store.compound_data(row.id)["aliases"]]
        if (
            row.cas == cas
            if cas
            else name.casefold() in {s.casefold() for s in aliases}
        ):
            matches.append(row)
    if len(matches) != 1 or page.total > len(page.items):
        raise ValueError(f"Expected unique databank match for {cas or name}")
    return matches[0]


def package(node, components, allow_water, issue):
    kind = field(node, "Type").removeprefix("DWSIM.Thermodynamics.PropertyPackages.")
    method = {
        "SteamTablesPropertyPackage": "iapws95",
        "RaoultPropertyPackage": "ideal",
        "PengRobinsonPropertyPackage": "peng_robinson",
    }.get(kind)
    pairs = {}
    for child in node:
        key = child.tag
        raw = (child.text or "").strip()
        if "override" in key.lower() or key == "ForcedSolids":
            if len(child) or child.attrib or raw not in ("", "false", "{}", "[]"):
                issue(key, raw, "Unsupported property override")
        if not key.startswith("InteractionParameters"):
            continue
        if raw or child.attrib:
            issue(key, raw or child.attrib, "Unrecognized interaction data")
        for row in child:
            attrs = row.attrib
            where = f"{key}/{row.tag}"
            if (
                method != "peng_robinson"
                or key not in ("InteractionParameters", "InteractionParameters_PR")
                or row.tag != "InteractionParameter"
            ):
                issue(
                    where,
                    attrs,
                    "Unsupported interaction basis. No implicit parameter conversion.",
                )
                continue
            try:
                pair = tuple(
                    sorted(components[attrs[k]].id for k in ("Compound1", "Compound2"))
                )
                value = float(attrs["Value"])
                if (
                    len(row)
                    or (row.text or "").strip()
                    or pair[0] == pair[1]
                    or pair in pairs
                    or not isfinite(value)
                    or attrs.keys() - {"Compound1", "Compound2", "Value"}
                ):
                    raise ValueError
                pairs[pair] = value
            except (ValueError, KeyError):
                issue(where, attrs, "Ambiguous PR interaction")
    if not method:
        issue("Type", field(node, "Type"), "Unsupported property package")
        return
    ids = [c.id for c in components.values()]
    water = method == "iapws95"
    if water:
        issue(
            "Type",
            kind,
            "IF97 → IAPWS95 model difference. Requires --allow-if97-to-iapws95 and subcooled pure water.",
            "warning" if allow_water else "error",
        )
    if method == "peng_robinson":
        for pair in combinations(sorted(ids), 2):
            if pair not in pairs:
                issue("InteractionParameters", list(pair), "Missing explicit PR kij")
    result = validate_package(
        dict(
            method=method,
            components=ids,
            phases="L" if water else "VL",
            state="TPx" if water else "FTPx",
            bips=[dict(pair=p, kij=k) for p, k in pairs.items()],
        )
    )
    for item in result.issues:
        issue(
            "Type",
            kind,
            item.message,
            item.severity if item.severity == "error" else "warning",
        )
    return result


class LiquidWater:
    """Use the mapped package itself for molecular weight and saturation."""

    def __init__(self):
        import pyomo.environ as pyo
        from idaes.models.properties.iapws95 import (
            Iapws95ParameterBlock,
            PhaseType,
            StateVars,
        )

        model = self.model = pyo.ConcreteModel()
        model.water = Iapws95ParameterBlock(
            phase_presentation=PhaseType.L, state_vars=StateVars.TPX
        )
        model.state = model.water.build_state_block([0], defined_state=True)
        self.mw = pyo.value(model.water.mw)

    def check(self, t, p):
        from pyomo.environ import value

        state = self.model.state[0]
        water = self.model.water
        if not (
            value(water.temperature_trip) <= t < value(water.temperature_crit)
            and p <= value(water.pressure_max)
        ):
            raise ValueError(f"Outside liquid water range at {t} K, {p} Pa")
        state.temperature.set_value(t)
        if not p > value(state.pressure_sat):
            raise ValueError(f"Water is not subcooled at {t} K, {p} Pa")
