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
"""Solid branches of conserved-equilibrium states from the optional epcsaft-pse package.

Such a state has its solid either present or absent, chosen at initialization. A
solver can converge on the wrong choice. A model with these states has already
imported their package, so nothing here imports it.
"""

import sys

from pyomo.common.collections import ComponentMap, ComponentSet
from pyomo.environ import Block, Constraint, Var

from idaes.core.initialization.initializer_base import StoreState
from idaes.core.util.model_serializer import from_json, to_json


def branch_error(m, targets=()):
    """Explain why a solution is on the wrong solid branch, or return None.

    With targets, only those units have to be right.
    """
    package = sys.modules.get("epcsaft_pse")
    if package is None:
        return None
    from .pipeline import _component

    try:
        for block in [_component(m, t) for t in targets] or [m]:
            package.check_saturation_branch(block)
    except package.SaturationBranchError as exc:
        return (
            "The solver converged, but not to a physical solution, because a solid "
            f"is on the wrong side of saturation. {exc} Initialize the flowsheet, "
            "then solve again."
        )
    return None


def branch_flags(block):
    """List what the package can switch: (component, fixed or active, value)."""
    package = sys.modules.get("epcsaft_pse.properties")
    if package is None:
        return []
    flags = []
    for b in block.component_data_objects(Block):
        if isinstance(b, package.ConservedEquilibriumStateData):
            ports = ComponentSet(
                v for s in b.define_state_vars().values() for v in s.values()
            )
            for v in b.component_data_objects(Var):
                if v not in ports:
                    flags.append((v, v.fixed, v.value))
            for c in b.component_data_objects((Block, Constraint)):
                flags.append((c, c.active, None))
    return flags


def _switch(c, flag, x):
    if c.ctype is Var:
        c.set_value(x, skip_validation=True)
        c.fixed = flag
    elif flag:
        c.activate()
    else:
        c.deactivate()


def restore_specs(block, state):
    """Restore an IDAES StoreState of block, but keep the solid branches it has now."""
    current = branch_flags(block)
    from_json(block, sd=state, wts=StoreState)
    for c, flag, x in current:
        if flag != (c.fixed if c.ctype is Var else c.active):
            _switch(c, flag, x)


def copy_branches(source, before, target):
    """Repeat on target what a run switched on its copy since branch_flags before."""
    before = ComponentMap((c, flag) for c, flag, _ in before)
    for c, flag, x in branch_flags(source):
        if flag != before.get(c, flag):
            _switch(target.find_component(c.name), flag, x)


def run_initializer(initializer, unit):
    """Initialize a unit. If it needs the other solid branch, let the unit choose it.

    Standard initializers restore active flags and refuse such a unit. Its own
    initialize() chooses the branch of the inlet and the outlet together.
    """
    package = sys.modules.get("epcsaft_pse")
    try:
        initializer.initialize(unit)
    except RuntimeError as exc:
        if package is None or not isinstance(exc, package.SaturationBranchError):
            raise
        # Some units leave variables fixed, or stop partway. A separator can do so to
        # a state that belongs to another unit.
        m = unit.model()
        state = to_json(m, wts=StoreState, return_dict=True)
        try:
            unit.initialize()
        except Exception:
            from_json(m, sd=state, wts=StoreState)
            raise
        restore_specs(m, state)
        initializer.initialize(unit)
