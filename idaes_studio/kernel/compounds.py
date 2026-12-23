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
"""Document entries that a change of the compounds in a property package affects."""

import re

from pyomo.core.base.block import BlockData
from pyomo.network import Port

from idaes.core import PhysicalParameterBlock
from idaes_studio.databank import store

# These hold port or stream names, which may equal the name of a compound.
_PORT_NAMES = ("inlet_list", "outlet_list")


def _compounds(block):
    bank = (block or {}).get("config", {}).get("$databank")
    return bank.get("components") if isinstance(bank, dict) else None


def _name(key):
    return (store.compound_data(key) or {}).get("name", key)


def _find(fs, path):
    try:
        return fs.find_component(path.removeprefix("fs."))
    except Exception:  # Free text is not always a valid component path.
        return None


def _package(obj):
    """The package of the nearest block that names exactly one, or None."""
    while obj is not None:
        if isinstance(obj, PhysicalParameterBlock):
            return obj
        config = getattr(obj, "config", None)
        for key in ("parameters", "property_package"):
            package = getattr(config, key, None)
            if isinstance(package, BlockData):
                # A reaction package names the property package behind it.
                return _package(package)
        obj = obj.parent_block()
    return None


def _refs(value):
    if isinstance(value, dict):
        if isinstance(value.get("$ref"), str):
            yield value["$ref"]
        value = list(value.values())
    if isinstance(value, list):
        for item in value:
            yield from _refs(item)


def _mentions(value, keys):
    """Whether a block configuration names one of the compounds."""
    if isinstance(value, dict):
        return any(
            k in keys
            or _mentions(
                list(v.values()) if k == "streams" and isinstance(v, dict) else v, keys
            )
            for k, v in value.items()
            if k not in (*_PORT_NAMES, "$ref")
        )
    if isinstance(value, list):
        return any(_mentions(item, keys) for item in value)
    return isinstance(value, str) and value in keys


def _targets(value):
    """Every text that can be a component path, and dynamic targets as paths."""
    if isinstance(value, dict):
        if value.get("component") and "unit" in value and "variable" in value:
            yield "{unit}.{variable}[0,{component}]".format_map(value)
        value = list(value.values())
    if isinstance(value, list):
        for item in value:
            yield from _targets(item)
    elif isinstance(value, str):
        yield value


class CompoundInUse(ValueError):
    """Entries that need a compound prevent its removal."""


class CompoundChange:
    """Compare the packages of two documents, and the models built from them.

    A name in a path can be a compound, a port or a stream. Only the rebuilt model
    shows which entries lost their variable.
    """

    def __init__(self, model, before, data):
        self.fs = model.fs
        self.before = before
        self.data = data
        self.specs = []
        self.removed = []
        self.changes = {}
        for name, block in before.property_packages.items():
            old = _compounds(block.model_dump())
            new = _compounds(data["property_packages"].get(name))
            if old and new and set(old) != set(new):
                self.changes[name] = old, new
        self.dropped = {n: set(o) - set(c) for n, (o, c) in self.changes.items()}

    def _used(self, block):
        """Property packages of a block, also those behind its reaction packages."""
        for ref in _refs(block.config):
            reaction = self.before.reaction_packages.get(ref)
            if reaction is not None:
                yield from self._used(reaction)
            elif ref in self.before.property_packages:
                yield ref

    def check(self):
        """Refuse an edit that the settings or streams of equipment prevent."""
        found = []
        for section, label in (
            ("reaction_packages", "reaction package"),
            ("units", "settings of"),
        ):
            for name, block in getattr(self.before, section).items():
                new = self.data[section].get(name)
                keys = self._dropped_from(block)
                if new is not None and _mentions(new["config"], keys):
                    found.append(f"{label} fs.{name}")
        self._refuse(found)
        self._refuse_mixed_arcs()

    def _dropped_from(self, block):
        return set().union(*(self.dropped.get(n, ()) for n in self._used(block)))

    def _lost(self, path, fs):
        """Whether the rebuilt flowsheet lacks the target with its compound."""
        if not set().union(*self.dropped.values()) & set(re.findall(r"\w+", path)):
            return False
        if _find(self.fs, path) is not None:
            return _find(fs, path) is None
        # Only a dynamic target can name a variable the steady model lacks.
        index = re.search(r"\[0,([^\]]+)\]$", path)
        unit = self.before.units.get(path.removeprefix("fs.").partition(".")[0])
        return bool(index and unit) and index[1] in self._dropped_from(unit)

    def apply(self, model, doc):
        """Remove the specifications of dropped compounds, or refuse the edit."""
        self.specs = doc.specs
        doc.specs = [s for s in self.specs if not self._lost(s.target, model.fs)]
        kept = {s.target for s in doc.specs}
        self.removed = list(
            dict.fromkeys(s.target for s in self.specs if s.target not in kept)
        )
        self._refuse(
            f"{label} fs.{path.removeprefix('fs.')}"
            for section, label in (
                ("optimization", "optimization setting"),
                ("initialization", "initialization setting"),
                ("costing", "costing entry"),
                ("dynamic", "dynamics entry"),
            )
            for path in dict.fromkeys(_targets(self.data.get(section)))
            if self._lost(path, model.fs)
        )

    def _refuse(self, entries):
        found = list(entries)
        if found:
            names = ", ".join(
                _name(k) for k in sorted(set().union(*self.dropped.values()))
            )
            more = f" and {len(found) - 3} more" if len(found) > 3 else ""
            raise CompoundInUse(
                f"Cannot remove {names} while other entries use it. "
                f"Change or remove these first: {', '.join(found[:3])}{more}."
            )

    def _refuse_mixed_arcs(self):
        """A stream needs the same compounds at both ends."""
        for name, arc in self.data["arcs"].items():
            ends = []
            for path in (arc["source"], arc["destination"]):
                port = _find(self.fs, path)
                if port is None or port.ctype is not Port:
                    break
                member = next((d for v in port.vars.values() for d in v.values()), None)
                package = _package(member) if member is not None else None
                if package is None:
                    break
                old = set(package.component_list)
                _, new = self.changes.get(package.local_name, (old, old))
                ends.append((old, set(new)))
            if len(ends) == 2 and ends[0][0] == ends[1][0] and ends[0][1] != ends[1][1]:
                raise ValueError(
                    f"Cannot change this package alone. fs.{name} connects it to "
                    "another package with the old compounds. Delete this stream, "
                    "change both packages, then connect the equipment again."
                )

    def _counterparts(self, path):
        """The path with each new compound in the place of an old one."""
        for old, new in self.changes.values():
            for key in old:
                for match in re.finditer(
                    rf"(?<=[\[,\s'\"]){re.escape(key)}(?=[\],\s'\"])", path
                ):
                    for added in (k for k in new if k not in old):
                        yield path[: match.start()] + added + path[match.end() :]

    def unspecified(self, model):
        """Free variables of new compounds beside those the user specified."""
        # The document tells what the user fixed. A failed run can fix more.
        fixed = {}
        for spec in self.specs:
            obj = _find(self.fs, spec.target)
            if spec.op in ("set_spec", "unfix_spec") and obj is not None:
                target, _ = fixed.get(obj.name, (spec.target, None))
                fixed[obj.name] = target, spec.op == "set_spec" and spec.fixed
        result = {}
        for target in (t for t, is_fixed in fixed.values() if is_fixed):
            for path in self._counterparts(target):
                var = _find(model.fs, path)
                if (
                    var is not None
                    and _find(self.fs, path) is None
                    and var.is_variable_type()
                    and not var.fixed
                ):
                    result.setdefault(var.name, path)
        return list(result.values())
