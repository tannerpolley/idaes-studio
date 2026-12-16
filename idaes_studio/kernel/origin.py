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
"""Record where Pyomo components were attached, including indexed components."""

from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
import sys

from pyomo.core.base.block import BlockData


class OriginTracker:
    """Observe only the constructing thread, without patching Pyomo globally."""

    def __init__(self, project_dir):
        self.root = Path(project_dir).resolve()
        self.origins = {}

    def runtime_hooks(self, hooks):
        """Pass the same provenance tracking to the S5 pipeline."""

        def wrap(hook):
            if hook is None:
                return None

            def invoke(model, **kwargs):
                return model._studio_tracker.run(model, hook, **kwargs)

            return invoke

        return replace(
            hooks,
            custom_init=wrap(hooks.custom_init),
            custom_scaling=wrap(hooks.custom_scaling),
        )

    @contextmanager
    def track(self, model):
        before = {id(c) for c in model.component_objects()}
        locations = {}
        previous = sys.getprofile()
        add_component = BlockData.add_component.__code__
        hooks = str(self.root / "hooks.py")
        custom = str(self.root / "custom") + "/"

        def observe(frame, event, arg):
            if event == "call" and frame.f_code is add_component:
                caller = frame.f_back
                while caller:
                    filename = caller.f_code.co_filename
                    if filename == hooks or filename.startswith(custom):
                        path = Path(filename).relative_to(self.root)
                        locations[id(frame.f_locals["val"])] = (
                            f"{path}:{caller.f_lineno}"
                        )
                        break
                    caller = caller.f_back

        sys.setprofile(observe)
        try:
            yield
        finally:
            sys.setprofile(previous)
        for component in model.component_objects():
            if id(component) in before:
                continue
            source = locations.get(id(component))
            if source:
                tag = {"origin": "code", "source": source}
                self.origins[component.name] = tag
                if component.is_indexed():
                    for item in component.values():
                        if hasattr(item, "name"):
                            self.origins[item.name] = tag

    def run(self, model, hook, **kwargs):
        if hook is not None:
            with self.track(model):
                return hook(model, **kwargs)
        return None
