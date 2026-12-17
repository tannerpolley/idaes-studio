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
"""Deterministic engineering edits for common workstation requests."""

import math
import re
from hashlib import sha256
from idaes.studio.contracts import BuildPlan

CAPABILITIES = "I can plan: adding a heater or cooler before or after equipment; changing a fixed equipment specification; changing a feed condition."
_NUMBER = r"([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?)\s*([°a-z/%]*)"
_INSERT = re.compile(
    r"(?:add|insert|place) (?:an? )?(cooler|heater|aftercooler|preheater) (after|downstream of|before|upstream of) (.+?)(?: (to|at|(?:with )?(?:a )?duty(?: of)?) "
    + _NUMBER
    + r")?$",
    re.I,
)
_QUANTITIES = {
    "pressure drop": (r"deltaP", "Pa"),
    "outlet pressure": (r"(?:outlet|properties_out\[[^]]+\])\.pressure", "Pa"),
    "outlet temperature": (r"properties_out\[[^]]+\]\.temperature", "K"),
    "heat duty": (r"heat_duty|control_volume\.heat", "W"),
    "work": (r"work_mechanical|control_volume\.work", "W"),
    "efficiency": (r"efficiency_isentropic", None),
    "temperature": (r"properties\[[^]]+\]\.temperature", "K"),
    "pressure": (r"properties\[[^]]+\]\.pressure", "Pa"),
    "flow": (r"properties\[[^]]+\]\.flow_mol(?:_comp)?", "mol/s"),
}
_CHANGE = re.compile(
    r"(?:set|change|increase|decrease|raise|lower) (.+?) ("
    + "|".join(_QUANTITIES)
    + r"|duty) to "
    + _NUMBER,
    re.I,
)
_UNITS = {
    "k": ("K", 1, 0),
    "c": ("K", 1, 273.15),
    "f": ("K", 5 / 9, 273.15 - 32 * 5 / 9),
    "bar": ("Pa", 1e5, 0),
    "kpa": ("Pa", 1e3, 0),
    "pa": ("Pa", 1, 0),
    "atm": ("Pa", 101325, 0),
    "psi": ("Pa", 6894.757293, 0),
    "psia": ("Pa", 6894.757293, 0),
    "w": ("W", 1, 0),
    "kw": ("W", 1e3, 0),
    "mw": ("W", 1e6, 0),
    "btu/h": ("W", 0.29307107, 0),
    "mol/s": ("mol/s", 1, 0),
    "kmol/h": ("mol/s", 1000 / 3600, 0),
    "": (None, 1, 0),
    "%": (None, 0.01, 0),
}


def _equipment_type(unit):
    label = unit.type_id.split(":")[-1].replace("_", " ")
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", label).title()


def _resolve(phrase, doc, names):
    phrase = phrase.lower().removeprefix("the ")
    for labels in (
        names,
        {n: n for n in doc.units},
        {n: _equipment_type(u) for n, u in doc.units.items()},
    ):
        matches = [n for n in doc.units if labels.get(n, "").lower() == phrase]
        if matches:
            return matches
    return []


def _insert_position(positions, source, destination):
    src, dst = (positions.get(n, {}) for n in (source, destination))
    sx, dx = src.get("x", 0), dst.get("x", 0)
    sy, dy = src.get("y", 0), dst.get("y", 0)
    mx, my = (sx + dx) / 2, (sy + dy) / 2
    existing = [(p.get("x", 0), p.get("y", 0)) for p in positions.values()]

    def is_clear(cx, cy):
        return all(abs(cx - ux) >= 180 or abs(cy - uy) >= 200 for ux, uy in existing)

    candidates = (
        [
            (dx, min(sy, dy) - 40),
            (sx, min(sy, dy) - 240),
            (mx, min(sy, dy) - 280),
            (mx, max(sy, dy) + 280),
        ]
        if sx > dx
        else [
            (mx, my),
            (dx, sy),
            (sx, dy),
            (mx, min(sy, dy) - 280),
            (mx, max(sy, dy) + 280),
        ]
    )
    for cx, cy in candidates:
        if is_clear(cx, cy):
            return {"x": cx, "y": cy}
    top = min((uy for _, uy in existing), default=my)
    return {"x": mx, "y": top - 280}


def plan_builtin(message, document, projection, names) -> BuildPlan | str:
    text = " ".join(message.strip().rstrip(".").split())
    insert = _INSERT.fullmatch(text)
    change = _CHANGE.fullmatch(text)
    if insert:
        kind, where, phrase, setting, number, unit = insert.groups()
        kind = "cooler" if "cooler" in kind.lower() else "heater"
        temp = (setting or "").lower() in ("at", "to")
        units = "K" if temp else "W"
        if number is None:
            number, unit = (-50000.0 if kind == "cooler" else 50000.0), "W"
    elif change:
        phrase, quantity, number, unit = change.groups()
        quantity = quantity.lower()
        if quantity == "duty":
            quantity = "heat duty"
        pattern, units = _QUANTITIES[quantity]
    else:
        return CAPABILITIES
    matches = _resolve(phrase, document, names)

    def display(key):
        return names.get(key) or _equipment_type(document.units[key])

    if not matches:
        return "Which equipment do you mean? Please use its displayed name."
    if len(matches) > 1:
        return "Which equipment do you mean? " + ", ".join(map(display, matches))
    key = matches[0]
    label = display(key)
    conversion = _UNITS.get(unit.lower().removeprefix("°"))
    if not conversion or units != conversion[0]:
        return "Please give a value in the correct units for this quantity."
    value = float(number) * conversion[1] + conversion[2]
    if not math.isfinite(value):
        return "Please enter a finite value."
    if insert:
        after = where.lower() in ("after", "downstream of")
        arcs = [
            (n, a)
            for n, a in document.arcs.items()
            if (a.source if after else a.destination).split(".")[0] == key
        ]
        if not arcs:
            return f"There is no matching stream at {label}."
        if len(arcs) > 1:
            return "Which stream do you mean? " + ", ".join(
                names.get(n)
                or display((a.destination if after else a.source).split(".")[0])
                for n, a in arcs
            )
        arc_name, arc = arcs[0]
        ends = [p.split(".")[0] for p in (arc.source, arc.destination)]
        package = next(
            (
                document.units[n].config["property_package"]
                for n in ends
                if document.units[n].config.get("property_package")
            ),
            None,
        )
        if not package:
            return "Please select a property package for this stream."
        i = 1
        while f"{kind}_{i}" in document.units or any(
            f"{kind}_{i}_{side}" in document.arcs for side in ("in", "out")
        ):
            i += 1
        name = f"{kind}_{i}"
        title = f"{kind.title()} {i}"
        positions = dict(document.canvas.get("positions", {}))
        positions[name] = _insert_position(positions, *ends)
        target = name + (
            ".control_volume.properties_out[0].temperature" if temp else ".heat_duty[0]"
        )
        ops = [
            dict(op="remove_arc", name=arc_name),
            dict(
                op="add_unit",
                name=name,
                type_id="idaes.models.unit_models.heater:Heater",
                config=dict(property_package=package),
            ),
            dict(
                op="add_arc",
                name=name + "_in",
                source=arc.source,
                destination=name + ".inlet",
            ),
            dict(
                op="add_arc",
                name=name + "_out",
                source=name + ".outlet",
                destination=arc.destination,
            ),
        ]
        summary = f"Add {title} {'after' if after else 'before'} {label}."
        changes = [
            dict(
                kind="disconnect",
                description=f"Disconnect {display(ends[0])} from {display(ends[1])}.",
            ),
            dict(kind="add_equipment", description=summary),
            dict(
                kind="connect",
                description=f"Connect {display(ends[0])} to {title} and {title} to {display(ends[1])}.",
            ),
        ]
        basis = (
            "outlet temperature"
            if temp
            else ("cooling duty" if kind == "cooler" else "heating duty")
        )
        note = f"The {basis} assumes no pressure drop. Adjust it before building if needed."
        assumption = "outlet_temperature" if temp else "duty"
        caption = kind.title() + (" outlet temperature" if temp else " heat duty")
    else:
        if (
            quantity in ("pressure", "temperature", "flow")
            and document.units[key].type_id.split(":")[-1] != "Feed"
        ):
            return "Please select a feed for this condition."
        prefix = f"fs.{key}."
        targets = [
            v.name
            for v in projection.variables
            if v.fixed
            and v.name.startswith(prefix)
            and re.search(
                r"(?:^|\.)(?:" + pattern + r")(?:\[[^]]+\])?$", v.name[len(prefix) :]
            )
        ]
        if not targets:
            return f"The {quantity} is not fixed for {label}."
        if len(targets) > 1:
            return f"Which {quantity} do you mean for {label}?"
        target = targets[0].removeprefix("fs.")
        caption = f"{label} {quantity}"
        note = "Replaces the current fixed specification while preserving other process conditions."
        assumption = quantity.replace(" ", "_")
        summary = f"Change the {quantity} for {label}."
        ops = []
        changes = []
    index = len(ops)
    ops.append(dict(op="set_spec", target=target, value=value, units=units))
    changes.append(dict(kind="specify", description=f"Set {caption}."))
    if insert:
        ops.append(dict(op="update_canvas_layout", layout={"positions": positions}))
    return BuildPlan(
        plan_id=sha256(f"{projection.rev}:{message}".encode()).hexdigest(),
        request=message,
        planner="builtin",
        summary=summary,
        rev=projection.rev,
        ops=ops,
        changes=changes,
        assumptions=[
            dict(
                key=assumption,
                label=caption,
                value=value,
                units=units,
                op_index=index,
                note=note,
            )
        ],
    )
