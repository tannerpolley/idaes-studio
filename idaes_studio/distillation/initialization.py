"""Seed actual IDAES trays, then solve the connected column by continuation."""

from pyomo.core.expr.numeric_expr import SumExpression
from pyomo.environ import Block, Constraint, Var, check_optimal_termination, value
from idaes.core.solvers import get_solver
from idaes.core.util.initialization import propagate_state
from idaes.core.util.model_statistics import degrees_of_freedom
from idaes.core.scaling import get_scaling_factor
from idaes.models.properties.modular_properties.phase_equil.smooth_VLE import SmoothVLE

from .fug import binary_start, equilibrium, feed_state, flash


def trays(col):
    return [
        *col.rectification_section.values(),
        col.feed_tray,
        *col.stripping_section.values(),
    ]


def _normal(weights):
    total = sum(weights.values())
    return {i: v / total for i, v in weights.items()}


def _seeds(col, feed, fug, solver, optarg):
    package = col.config.property_package
    z = feed["mole_frac_comp"]
    flow = feed["flow_mol"]
    if fug:
        q, k, r = fug["q"], fug["relative_volatility"], fug["reflux_ratio"]
        d = fug["distillate"]["flow_mol_s"]
        xd, xb = (fug[key]["mole_frac"] for key in ("distillate", "bottoms"))
    else:
        # No shortcut targets: use the CMO traffic balance with current ratios
        # and one equilibrium enrichment in either direction as starting values.
        _, q, k = equilibrium(package, feed, solver, optarg)
        r = value(col.condenser.reflux_ratio)
        s = value(col.reboiler.boilup_ratio)
        d = flow * (s + 1 - q) / (r + 1 + s)
        xd = _normal({i: v * k[i] for i, v in z.items()})
        xb = _normal({i: v / k[i] for i, v in z.items()})
        if (
            len(z) == len(col.config.product_specs) == 2
            and col.config.condenser_type.name == "totalCondenser"
        ):
            r, top, bottom = binary_start(
                feed, k, q, col.config.product_specs, col.config.number_of_trays + 1
            )
            d, xd, xb = top["flow_mol_s"], top["mole_frac"], bottom["mole_frac"]
    reflux, v = r * d, (r + 1) * d
    lp, vp = reflux + q * flow, v - (1 - q) * flow
    if min(reflux, v, lp, vp, flow - d) <= 0:
        raise ValueError("Nonpositive internal traffic")
    pressures = [value(col.condenser.condenser_pressure[0])]
    for tray in trays(col):
        pressures.append(
            pressures[-1] - (value(tray.deltaP[0]) if hasattr(tray, "deltaP") else 0)
        )
    pressures.append(
        pressures[-1]
        + (value(col.reboiler.deltaP[0]) if hasattr(col.reboiler, "deltaP") else 0)
    )

    def endpoint(x, p):
        state = flash(package, dict(feed, pressure=p, mole_frac_comp=x), solver, optarg)
        return value(next(iter(state.temperature_bubble.values())))

    top, bottom = endpoint(xd, pressures[0]), endpoint(xb, pressures[-1])
    f = col.config.feed_tray_location
    liquid, vapor = [], []
    for j, p in enumerate(pressures):
        frac = j / (len(pressures) - 1)
        x = {i: xd[i] * (1 - frac) + xb[i] * frac for i in z}
        y = _normal({i: v * k[i] for i, v in x.items()})
        state = dict(temperature=top + (bottom - top) * frac, pressure=p)
        liquid.append(dict(state, flow_mol=reflux if j < f else lp, mole_frac_comp=x))
        vapor.append(dict(state, flow_mol=v if j <= f else vp, mole_frac_comp=y))
    return liquid, vapor, dict(reflux_ratio=r, boilup_ratio=vp / (flow - d))


def _solve(block, opt, step):
    result = opt.solve(block)

    def violation(c):
        body = value(c.body)
        error = max(
            0,
            value(c.lower) - body if c.has_lb() else 0,
            body - value(c.upper) if c.has_ub() else 0,
        )
        scale = get_scaling_factor(c)
        if scale is None and isinstance(c.body, SumExpression):
            scale = 1 / max(1, *(abs(value(term)) for term in c.body.args))
        return error * (scale or 1), c.name

    worst = max(
        violation(c) for c in block.component_data_objects(Constraint, active=True)
    )
    if not check_optimal_termination(result) or worst[0] > 1e-6:
        bounds = [
            v.name
            for v in block.component_data_objects(Var)
            if not v.fixed
            and v.value is not None
            and any(b is not None and abs(v.value - b) < 1e-8 for b in v.bounds)
        ]
        raise RuntimeError(
            f"{step}: {result.solver.termination_condition}, largest scaled violation {worst}, active bounds {bounds[:8]}"
        )


def _smooth_params(col):
    if (
        SmoothVLE
        not in col.config.property_package.config.phase_equilibrium_state.values()
    ):
        return []
    return [
        p
        for b in col.component_data_objects(Block)
        for name in ("eps_1_Vap_Liq", "eps_2_Vap_Liq")
        if (p := b.component(name)) is not None
    ]


def _seed_inlet(port, args):
    for key, member in port.vars.items():
        for index, var in member.items():
            var.set_value(
                args[key][index[1]] if isinstance(index, tuple) else args[key]
            )


def initialize_column(col, fug, solver, optarg, outlvl):
    fixed = [(v, v.fixed, v.value) for v in col.component_data_objects(Var)]
    active = [
        (c, c.active)
        for c in (
            *col.component_objects(Constraint),
            *col.component_data_objects(Constraint),
        )
    ]
    params = [(p, value(p)) for p in _smooth_params(col)]
    flags = None
    complete = False
    try:
        sources = col.feed.sources() or col.feed_tray.feed.sources()
        for arc in sources:
            propagate_state(arc=arc)
        if not sources and any(
            not v.fixed for m in col.feed.vars.values() for v in m.values()
        ):
            raise ValueError("Fix or connect the column feed")
        feed = feed_state(col)
        for spec in col.config.product_specs:
            if (
                spec["kind"] == "recovery"
                and feed["mole_frac_comp"][spec["component"]] <= 0
            ):
                raise ValueError("Recovery requires nonzero feed component")
        ratios = col.operating_ratios()
        for name, ratio in ratios.items():
            if ratio.fixed == (name in col.product_equations):
                raise ValueError(
                    f"Fix {name} or replace it with one product specification"
                )
        for tray in trays(col):
            for key in ("liq_side_sf", "vap_side_sf"):
                split = tray.component(key)
                if split is not None and (not split.fixed or not 0 <= value(split) < 1):
                    raise ValueError("Fix all side draw fractions in [0, 1)")
        options = dict(solver=solver, optarg=optarg, outlvl=outlvl)
        opt = get_solver(
            solver, {"tol": 1e-10, "constr_viol_tol": 1e-9, **(optarg or {})}
        )
        liquid, vapor, guess = _seeds(col, feed, fug, solver, optarg)
        for name, eq in col.product_equations.items():
            eq.deactivate()
            ratios[name].fix(guess[name])
        for p, _ in params:
            p.set_value(p.default())

        def seed(tray, j, **extra):
            return tray.initialize(
                state_args_liq=liquid[j - 1],
                state_args_vap=vapor[j + 1],
                **options,
                **extra,
            )

        flags = seed(col.feed_tray, col.config.feed_tray_location, state_args_feed=feed)
        if degrees_of_freedom(col) != 0:
            raise ValueError(f"Column has {degrees_of_freedom(col)} degrees of freedom")
        cond = col.condenser
        _seed_inlet(cond.inlet, vapor[1])
        if col.config.condenser_temperature_spec.name == "customTemperature":
            cv = cond.control_volume
            held = cv.initialize(state_args=vapor[1], hold_state=True, **options)
            try:
                _solve(cond, opt, "custom condenser")
            finally:
                cv.release_state(flags=held)
        else:
            cond.initialize(state_args=vapor[1], **options)
        _seed_inlet(col.reboiler.inlet, liquid[-2])
        col.reboiler.initialize(state_args=liquid[-2], **options)
        for j, tray in col.rectification_section.items():
            seed(tray, j)
        for j in reversed(list(col.stripping_section)):
            seed(col.stripping_section[j], j)
        _solve(col, opt, "default smoothing")
        previous = "default"
        # Preserve tiny incipient phase fractions when warm-starting IPOPT.
        if col.config.condenser_temperature_spec.name == "customTemperature" or len(
            col.product_equations
        ):
            opt.options.setdefault("bound_push", 1e-10)
        for eps in (1e-4, 1e-6, 1e-8) if params else ():
            for p, _ in params:
                p.set_value(eps)
            _solve(col, opt, f"SmoothVLE {eps:g} K, last completed {previous}")
            previous = f"{eps:g} K"
        if len(col.product_equations):
            for name, eq in col.product_equations.items():
                ratios[name].unfix()
                eq.activate()
            _solve(col, opt, f"product specifications, last completed {previous}")
        complete = True
    finally:
        if flags is not None:
            col.feed_tray.properties_in_feed.release_state(flags=flags, outlvl=outlvl)
        for v, was_fixed, original in fixed:
            if was_fixed:
                v.fix(original)
            else:
                v.unfix()
        for c, enabled in active:
            if enabled != c.active:
                c.activate() if enabled else c.deactivate()
        if not complete:
            for p, original in params:
                p.set_value(original)
