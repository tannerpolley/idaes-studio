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
_PORT_SETS = ("outlet_idx", "streams")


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


def _indices(obj):
    """Index values of a component and its blocks, without port names."""
    while obj is not None:
        index = obj.index() if hasattr(obj, "index") else None
        index = index if isinstance(index, tuple) else (index,)
        sets = list(obj.parent_component().index_set().subsets())
        if len(sets) == len(index):
            index = [i for i, s in zip(index, sets) if s.local_name not in _PORT_SETS]
        yield from index
        obj = obj.parent_block()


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
            k in keys or _mentions(v, keys)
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


class CompoundChange:
    """Compare the packages of two documents, using the model of the first one."""

    def __init__(self, model, before, data):
        self.fs = model.fs
        self.before = before
        self.data = data
        self.removed = []
        self.changes = {}
        for name, block in before.property_packages.items():
            old = _compounds(block.model_dump())
            new = _compounds(data["property_packages"].get(name))
            if old and new and set(old) != set(new):
                self.changes[name] = old, new
        self.dropped = {n: set(o) - set(c) for n, (o, c) in self.changes.items()}

    def _owner(self, path):
        """The packages that an entry may belong to, and its component."""
        obj = _find(self.fs, path)
        package = _package(obj) if obj is not None else None
        if package is not None:
            names = [package.local_name] if package.parent_block() is self.fs else []
        else:
            # A shared variable of equipment with several packages names none.
            unit = path.removeprefix("fs.").partition(".")[0]
            block = self.before.units.get(unit)
            names = list(dict.fromkeys(self._used(block))) if block else []
        return names, obj

    def _used(self, block):
        """Property packages of a block, also those behind its reaction packages."""
        for ref in _refs(block.config):
            reaction = self.before.reaction_packages.get(ref)
            if reaction is not None:
                yield from self._used(reaction)
            elif ref in self.before.property_packages:
                yield ref

    def _drops(self, path):
        """Whether an entry names a dropped compound. None means it is ambiguous."""
        names, obj = self._owner(path)
        dropped = set().union(*(self.dropped.get(n, ()) for n in names))
        if not dropped:
            return False
        if obj is None:
            # Only a dynamic target can name a variable the steady model lacks.
            index = re.search(r"\[0,([^\]]+)\]$", path)
            found = {index[1]} if index else set()
        else:
            found = set(_indices(obj))
            package = self.fs.component(names[0])
            if obj.parent_block() is package:
                found.add(obj.local_name)
            elif obj.parent_block().parent_block() is package:
                found.add(obj.parent_block().local_name)
        found &= dropped
        if not found:
            return False
        kept = set()
        for name in names:
            block = self.data["property_packages"].get(name)
            kept.update(_compounds(block) or self.fs.component(name).component_list)
        return None if found & kept else True

    def apply(self):
        """Remove the specifications of dropped compounds, or refuse the edit."""
        if any(self.dropped.values()):
            drops = {s.target: self._drops(s.target) for s in self.before.specs}
            self.removed = [t for t, drop in drops.items() if drop]
            self.data["specs"] = [
                s for s in self.data["specs"] if s["target"] not in self.removed
            ]
            self._refuse_other_entries([t for t, d in drops.items() if d is None])
        if self.changes:
            self._refuse_mixed_arcs()

    def _refuse_other_entries(self, specs):
        found = [f"specification fs.{p.removeprefix('fs.')}" for p in specs]
        for section, label in (
            ("optimization", "optimization setting"),
            ("initialization", "initialization setting"),
            ("costing", "costing entry"),
            ("dynamic", "dynamics entry"),
        ):
            for path in dict.fromkeys(_targets(self.data.get(section))):
                if self._drops(path) is not False:
                    found.append(f"{label} fs.{path.removeprefix('fs.')}")
        for section, label in (
            ("reaction_packages", "reaction package"),
            ("units", "settings of"),
        ):
            for name, block in getattr(self.before, section).items():
                new = self.data[section].get(name)
                keys = set().union(
                    *(self.dropped.get(ref, ()) for ref in self._used(block))
                )
                if new is not None and _mentions(new["config"], keys):
                    found.append(f"{label} fs.{name}")
        if found:
            names = ", ".join(
                _name(k) for k in sorted(set().union(*self.dropped.values()))
            )
            more = f" and {len(found) - 3} more" if len(found) > 3 else ""
            raise ValueError(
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

    def unspecified(self, model):
        """Free variables of new compounds beside those the user specified."""
        result = {}
        for spec in self.before.specs:
            names, obj = self._owner(spec.target)
            if spec.op != "set_spec" or not spec.fixed:
                continue
            # A later entry may have released the variable.
            if not getattr(obj, "fixed", False):
                continue
            index = set(_indices(obj))
            for name in names:
                old, new = self.changes.get(name, ((), ()))
                for key in index & set(old):
                    for added in (k for k in new if k not in old):
                        # The compound follows a port of the same name.
                        path = re.sub(
                            rf"(.*[\[,\s'\"]){re.escape(key)}(?=[\],\s'\"])",
                            rf"\g<1>{added}",
                            spec.target,
                        )
                        var = _find(model.fs, path)
                        if var is not None and var.is_variable_type() and not var.fixed:
                            result.setdefault(var.name, path)
        return list(result.values())
