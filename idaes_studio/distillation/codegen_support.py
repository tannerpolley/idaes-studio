"""Use the live column implementation as standalone source and parity oracle."""

from inspect import getsource

from .contracts import COLUMN


def render_column(expr):
    from . import fug, initialization, model

    if COLUMN not in expr.preamble:
        source = "\n\n".join(
            getsource(module) for module in (fug, initialization, model)
        )
        # The helpers precede their callers in the same standalone namespace.
        source = "\n".join(
            line for line in source.splitlines() if not line.startswith("from .")
        )
        # IDAES registers the decorated class in sys.modules, while runpy
        # executes the generated script with a separate globals dictionary.
        expr.preamble[COLUMN] = (
            source + "\nStudioTrayColumn = sys.modules[__name__].StudioTrayColumn\n\n"
        )
    return "StudioTrayColumn"


def reference_map(col):
    from pyomo.environ import value
    from .initialization import trays

    result = {}
    for unit in [col.condenser, *trays(col), col.reboiler]:
        state = getattr(unit, "control_volume", unit).properties_out[0]
        terms = [
            state.temperature,
            state.pressure,
            *state.mole_frac_phase_comp.values(),
        ]
        for name in (
            "reflux",
            "distillate",
            "vapor_outlet",
            "liq_out",
            "vap_out",
            "liq_side_draw",
            "vap_side_draw",
            "bottoms",
            "vapor_reboil",
        ):
            port = unit.component(name)
            if port is not None:
                terms.append(port.flow_mol[0])
        if hasattr(unit, "heat_duty"):
            terms.append(unit.heat_duty[0])
        result.update({term.name: value(term) for term in terms})
    return result


def column_reference(doc, root):
    names = [name for name, block in doc.units.items() if block.type_id == COLUMN]
    if not names:
        return None
    from pyomo.contrib.solver.solvers.ipopt import Ipopt
    from pyomo.contrib.solver.common.results import SolutionStatus
    from ..kernel.builder import build_model

    from ..kernel.specs import _optimize
    from ..workspace import load_hooks
    from dataclasses import replace

    # Generated scripts initialize with the declared fixed specifications.
    hooks = load_hooks(root)
    model = build_model(
        doc.model_copy(update={"mode": "simulate"}),
        root,
        hooks=replace(hooks, custom_scaling=None),
    )
    strategy = doc.initialization.get("strategy", "auto")
    if strategy == "hook" or (strategy == "auto" and hooks.custom_init):
        hooks.custom_init(model)
    else:
        opts = doc.initialization.get("options", {}) if strategy == "legacy" else {}
        for name in doc.initialization.get("targets") or doc.units:
            model.fs.find_component(name).initialize(**opts)
    if hooks.custom_scaling:
        hooks.custom_scaling(model)
    if doc.mode == "optimize":
        _optimize(model, doc.optimization, hooks, model._studio_overrides)
    solver = Ipopt()
    solver.config.writer_config.linear_presolve = False
    solver.config.solver_options.update(
        doc.solver.get("options", {k: v for k, v in doc.solver.items() if k != "name"})
    )
    result = solver.solve(model)
    if result.solution_status != SolutionStatus.optimal:
        raise RuntimeError(str(result.termination_condition))
    return {
        k: v
        for name in names
        for k, v in reference_map(model.fs.component(name)).items()
    }
