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
"""Decide what a change of the compounds in a property package removes."""

import re

from pyomo.environ import Block

from idaes.core import StateBlockData
from idaes_studio.databank import store
from idaes_studio.dynamics.core import missing_entries

from .specs import apply_specs


def _compounds(block):
    bank = block.config.get("$databank") if block else None
    return bank.get("components") if isinstance(bank, dict) else None


def _name(key):
    return (store.compound_data(key) or {}).get("name", key)


def _some(entries):
    more = f" and {len(entries) - 3} more" if len(entries) > 3 else ""
    return ", ".join(entries[:3]) + more


def _find(model, path):
    try:
        return model.fs.find_component(path.removeprefix("fs."))
    except Exception:  # Free text is not always a valid component path.
        return None


def _targets(value):
    """Every text that can be a component path."""
    if isinstance(value, dict):
        value = [*value, *value.values()]
    if isinstance(value, list):
        for item in value:
            yield from _targets(item)
    elif isinstance(value, str):
        yield value


def _states(model, targets):
    """The state variables of each state block that initialization reaches."""
    roots = [_find(model, target) for target in targets] if targets else [model.fs]
    paths = tuple(f"{r.name}{end}" for r in roots if r is not None for end in ".[")
    return {
        block.name: block.define_state_vars()
        for block in model.component_data_objects(Block)
        if isinstance(block, StateBlockData) and f"{block.name}.".startswith(paths)
    }


def _indices(value, prefix=()):
    if isinstance(value, dict):
        for key, item in value.items():
            yield from _indices(item, (*prefix, key))
    else:
        yield prefix if len(prefix) > 1 else prefix[0]


def _misfits(options, old, new, prefix=""):
    """Initial values that fit the state variables in old, but not those in new."""
    for key, item in options.items() if isinstance(options, dict) else ():
        if not (isinstance(item, dict) and key in old and key in new):
            yield from _misfits(item, old, new, f"{prefix}{key}.")
            continue
        given, before, after = set(_indices(item)), set(old[key]), set(new[key])
        # IDAES needs a value for every index and ignores the others.
        covered = before <= given and not after <= given
        if covered or given == before != after:
            yield prefix + key


class CompoundInUse(ValueError):
    """Entries that need a compound prevent its removal."""


class CompoundChange:
    """Compare two builds of the edited document that differ only in the compounds.

    An entry that resolves with the old compounds and not with the new ones is lost
    because of the compounds. Both models are separate from the published one, since
    a lookup in a state block can add components.
    """

    def __init__(self, before, doc):
        self.before = before
        self.doc = doc
        self.changes = {}
        for name, block in before.property_packages.items():
            old = _compounds(block)
            new = _compounds(doc.property_packages.get(name))
            if old and new and set(old) != set(new):
                self.changes[name] = old, new

    def _with_old_compounds(self):
        doc = self.doc.model_copy(deep=True)
        for name, (old, _) in self.changes.items():
            # Interaction values do not change which components exist.
            bank = doc.property_packages[name].config["$databank"]
            bank.update(components=old, bips=[])
        return doc

    def apply(self, build):
        """Remove the specifications of dropped compounds, or refuse the edit."""
        try:
            new = build(self.doc)
        except Exception as exc:
            try:
                reason = self._reason(exc, build)
            except Exception:  # The old compounds do not build either.
                reason = None
            if reason is None:
                raise
            raise CompoundInUse(reason) from exc
        try:
            old, separable = build(self._with_old_compounds()), True
        except Exception:  # Other changes in this edit fit only the new compounds.
            old, separable = build(self.before), False

        def lost(path, model=old):
            # An error in the new model is not a missing target.
            return (
                _find(model, path) is not None
                and new.fs.find_component(path.removeprefix("fs.")) is None
            )

        specs, data = self.doc.specs, self.doc.model_dump()
        self.removed = [t for t in dict.fromkeys(s.target for s in specs) if lost(t)]
        settings = {
            f"{label} fs.{path.removeprefix('fs.')}": path
            for section, label in (
                ("optimization", "optimization setting"),
                ("costing", "costing entry"),
            )
            for path in _targets(list((data.get(section) or {}).values()))
        }
        plan = data.get("dynamic")

        def lost_settings(model):
            found = [entry for entry, path in settings.items() if lost(path, model)]
            if plan:
                before = missing_entries(model.fs, plan)
                found += [
                    f"dynamics entry fs.{entry}"
                    for entry in missing_entries(new.fs, plan)
                    if entry not in before
                ]
            return found

        used = lost_settings(old)
        if not separable and (self.removed or used):
            raise CompoundInUse(
                "Studio cannot tell whether the compounds or the other changes in this "
                f"edit remove {_some([*self.removed, *used])}. Remove these entries in "
                "the same edit, or change the compounds in a separate edit."
            )
        if used:
            dropped = {k for o, n in self.changes.values() for k in set(o) - set(n)}
            raise CompoundInUse(
                f"Cannot remove {', '.join(map(_name, sorted(dropped)))} while other "
                f"entries use it. Change or remove these first: {_some(used)}."
            )
        if (settings or plan) and separable:
            # Nothing else checks these. Another change in this edit can remove them.
            used = lost_settings(build(self.before))
            if used:
                raise CompoundInUse(
                    "Other changes in this edit remove targets that are in use. "
                    f"Change or remove these first: {_some(used)}."
                )
        self._check_initial_values(old, new)
        self.doc.specs = [s for s in specs if s.target not in self.removed]
        apply_specs(new, self.doc)
        # Only the same document with the old compounds shows what they add.
        self.unspecified = self._unspecified(specs, old, new) if separable else []

    def _reason(self, exc, build):
        """Name what does not fit the new compounds, if the old ones still build."""
        failed = getattr(exc, "failed_block", None)
        if failed in self.doc.property_packages:
            return None
        build(self._with_old_compounds())
        if failed is not None:
            reaction = failed in self.doc.reaction_packages
            return (
                "Equipment does not fit the new compounds. Change or remove these "
                f"first: {'reaction package' if reaction else 'settings of'} "
                f"fs.{failed}. Reported error: {exc}"
            )
        ports = build(self.doc.model_copy(update={"arcs": {}}))
        for name, arc in self.doc.arcs.items():
            source, destination = (
                {n: set(v) for n, v in _find(ports, path).vars.items()}
                for path in (arc.source, arc.destination)
            )
            if source != destination:
                return (
                    f"Cannot change this package alone. fs.{name} connects it to "
                    "another package with the old compounds. Delete this stream, "
                    "change both packages, then connect the equipment again."
                )
        return None

    def _check_initial_values(self, old, new):
        settings = self.doc.initialization
        options, targets = settings.get("options"), settings.get("targets")
        if not options:
            return
        after = _states(new, targets)
        found = dict.fromkeys(
            f"initialization option {path}"
            for name, states in _states(old, targets).items()
            for path in _misfits(options, states, after.get(name, {}))
        )
        if found:
            raise CompoundInUse(
                "Initial values do not fit the new compounds. Change or remove these "
                f"first: {_some(list(found))}."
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

    def _unspecified(self, specs, old, new):
        """Free variables of new compounds beside those the user specified."""
        # The document tells what the user fixed. A failed run can fix more.
        fixed = {}
        for spec in specs:
            obj = _find(old, spec.target)
            if spec.op in ("set_spec", "unfix_spec") and obj is not None:
                target, _ = fixed.get(obj.name, (spec.target, None))
                fixed[obj.name] = target, spec.op == "set_spec" and spec.fixed
        result = {}
        for target in (t for t, is_fixed in fixed.values() if is_fixed):
            for path in self._counterparts(target):
                var = _find(new, path)
                if (
                    var is not None
                    and _find(old, path) is None
                    and var.is_variable_type()
                    and not var.fixed
                ):
                    result.setdefault(var.name, path)
        return list(result.values())
