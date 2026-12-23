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
"""Remember which scaling factors Studio set, so that a later run can replace them.

Specifications, hooks and model code own every other factor. The record is a
suffix, so rollbacks, snapshots and copies of the model keep it with the factors.
"""

from contextlib import contextmanager

from pyomo.common.collections import ComponentMap
from pyomo.environ import Suffix


def _suffixes(m):
    return (s for s in m.component_objects(Suffix) if s.local_name == "scaling_factor")


def _factors(m):
    return ComponentMap(item for suffix in _suffixes(m) for item in suffix.items())


def add_record(m):
    if m.component("_studio_scaling") is None:
        m._studio_scaling = Suffix(direction=Suffix.LOCAL)
    return m._studio_scaling


@contextmanager
def own_scaling(m):
    """Record the factors that this block adds. Call hooks before it."""
    existing = _factors(m)
    try:
        yield
    finally:
        record = add_record(m)
        for component, factor in _factors(m).items():
            if component not in existing:
                record[component] = factor


def drop_own_scaling(m, component=None):
    """Remove Studio's factors, or only that of one component.

    A recorded factor with another value has been replaced since.
    """
    record = m.component("_studio_scaling")
    if not record:
        return
    owned = list(record) if component is None else [component]
    for suffix in _suffixes(m):
        for c in owned:
            if c in record and suffix.get(c) == record[c]:
                del suffix[c]
    for c in owned:
        record.pop(c, None)
