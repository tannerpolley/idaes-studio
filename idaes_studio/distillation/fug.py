"""Single-feed, total-condenser FUG with constant volatility and molar overflow."""

from math import ceil, exp, isfinite, log, nextafter, sqrt

from pyomo.environ import ConcreteModel, value
from numpy.linalg import LinAlgError, solve as linear_solve
from scipy.optimize import brentq, least_squares
from scipy.special import expit, logit


def feed_state(column):
    port = column.feed
    z = {
        i: value(port.mole_frac_comp[0, i])
        for i in column.config.property_package.component_list
    }
    feed = dict(
        flow_mol=value(port.flow_mol[0]),
        temperature=value(port.temperature[0]),
        pressure=value(port.pressure[0]),
        mole_frac_comp=z,
    )
    if (
        min(z.values()) < 0
        or abs(sum(z.values()) - 1) > 1e-8
        or min(feed[k] for k in ("flow_mol", "temperature", "pressure")) <= 0
    ):
        raise ValueError("A positive feed with normalized mole fractions is required")
    return feed


def flash(package, feed, solver=None, optarg=None):
    """Solve a temporary, defined-state FTPx block without altering the feed."""
    model = ConcreteModel()
    model.flash = package.build_state_block([0], defined_state=True)
    state = model.flash[0]
    for name, var in state.define_state_vars().items():
        for index, member in var.items():
            member.fix(feed[name][index] if var.is_indexed() else feed[name])
    model.flash.initialize(solver=solver, optarg=optarg)
    return state


def equilibrium(package, feed, solver=None, optarg=None, keys=None):
    state = flash(package, feed, solver, optarg)
    pair = next(iter(state.temperature_bubble))
    temp = feed["temperature"]
    bubble, dew = (
        value(state.temperature_bubble[pair]),
        value(state.temperature_dew[pair]),
    )
    z = feed["mole_frac_comp"]
    if min(z.values()) <= 0:
        raise ValueError("Feed phase data require positive component fractions")
    if keys:
        lk, hk = keys
        for i in (lk, hk):
            if (
                min(
                    value(state._mole_frac_tbub[pair, i]),
                    value(state._mole_frac_tdew[pair, i]),
                )
                <= 0
            ):
                raise ValueError("Missing incipient key phase data")
        if value(state._mole_frac_tbub[pair, lk]) / z[lk] <= value(
            state._mole_frac_tbub[pair, hk]
        ) / z[hk] or z[lk] / value(state._mole_frac_tdew[pair, lk]) <= z[hk] / value(
            state._mole_frac_tdew[pair, hk]
        ):
            raise ValueError("Reversed key order or volatility crossing")
    if temp <= bubble:
        q, temp = 1.0, bubble
        k = {i: value(state._mole_frac_tbub[pair, i]) / z[i] for i in z}
    elif temp >= dew:
        q, temp = 0.0, dew
        k = {i: z[i] / value(state._mole_frac_tdew[pair, i]) for i in z}
    else:
        q = value(state.flow_mol_phase["Liq"]) / feed["flow_mol"]
        x = state.mole_frac_phase_comp
        k = {i: value(x["Vap", i]) / value(x["Liq", i]) for i in z}
    if any(not isfinite(v) or v <= 0 for v in k.values()) or not 0 <= q <= 1:
        raise ValueError("Invalid equilibrium data")
    return temp, q, k


def product(rates, inlet):
    flow = sum(rates.values())
    if flow <= 0 or any(v < 0 for v in rates.values()):
        raise ValueError("Nonphysical product split")
    return dict(
        flow_mol_s=flow,
        mole_frac={i: v / flow for i, v in rates.items()},
        recovery={i: v / inlet[i] if inlet[i] else None for i, v in rates.items()},
    )


def split(feed, alpha, lk, hk, targets):
    z = feed["mole_frac_comp"]
    inlet = {i: feed["flow_mol"] * v for i, v in z.items()}

    def distribute(rl, rh):
        if not (0 < rl < 1 and 0 < rh < 1):
            raise ValueError("Nonphysical key recoveries")
        nmin = (logit(rl) + logit(rh)) / log(alpha[lk])
        d = {
            i: rate * expit(nmin * log(alpha[i]) - logit(rh))
            for i, rate in inlet.items()
        }
        d[lk], d[hk] = inlet[lk] * rl, inlet[hk] * (1 - rh)
        return (
            nmin,
            product(d, inlet),
            product({i: v - d[i] for i, v in inlet.items()}, inlet),
        )

    if targets["kind"] == "recovery":
        result = distribute(targets["light_to_distillate"], targets["heavy_to_bottoms"])
    else:
        xd, xb = targets["distillate_light"], targets["bottoms_heavy"]
        if len(z) == 2:
            if xd + xb <= 1:
                raise ValueError("Inconsistent binary purities")
            cut = (z[lk] - (1 - xb)) / (xd - (1 - xb))
            result = distribute(cut * xd / z[lk], (1 - cut) * xb / z[hk])
        else:

            def residual(r):
                _, d, b = distribute(*r)
                return [d["mole_frac"][lk] - xd, b["mole_frac"][hk] - xb]

            fit = least_squares(
                residual, [0.9, 0.9], bounds=(0, 1), gtol=1e-13, ftol=1e-13, xtol=1e-13
            )
            if not fit.success or max(abs(fit.fun)) > 1e-8:
                raise ValueError(f"Inconsistent purities, residuals {fit.fun.tolist()}")
            result = distribute(*fit.x)
    if result[0] <= 0:
        raise ValueError("Light key must be enriched overhead")
    return result


def minimum_reflux(alpha, z, lk, q, d):
    a = alpha[lk]

    def underwood(t, composition):
        return sum(alpha[i] * v / (alpha[i] - t) for i, v in composition.items())

    theta = brentq(
        lambda t: underwood(t, z) - (1 - q), nextafter(1, a), nextafter(a, 1)
    )
    rmin = underwood(theta, d["mole_frac"]) - 1
    return theta, rmin


def _gilliland_complement(x):
    return exp((1 + 54.4 * x) * (x - 1) / ((11 + 117.2 * x) * sqrt(x))) if x else 0.0


def binary_start(feed, k, q, specs, stages):
    """Infer a CMO start from two independent liquid targets, without user FUG input.

    Solve the two linear balances for component distillate rates per unit
    feed, then invert Gilliland at the installed equilibrium stage count.
    """
    z = feed["mole_frac_comp"]
    lk, hk = sorted(z, key=k.get, reverse=True)
    rows, rhs = [], []
    for spec in specs:
        target = spec["value"]
        comp = spec["component"]
        top = spec["product"] == "distillate"
        if spec["kind"] == "recovery":
            rows.append([int(i == comp) for i in (lk, hk)])
            rhs.append(z[comp] * (target if top else 1 - target))
        else:
            rows.append([int(i == comp) - target for i in (lk, hk)])
            rhs.append(0 if top else z[comp] - target)
    try:
        light, heavy = linear_solve(rows, rhs)
    except LinAlgError as exc:
        raise ValueError("Dependent binary product specifications") from exc
    alpha = {i: v / k[hk] for i, v in k.items()}
    nmin, d, b = split(
        feed,
        alpha,
        lk,
        hk,
        dict(
            kind="recovery",
            light_to_distillate=light / z[lk],
            heavy_to_bottoms=1 - heavy / z[hk],
        ),
    )
    _, minimum = minimum_reflux(alpha, z, lk, q, d)
    if stages <= nmin:
        raise ValueError(
            "Insufficient stages at total reflux for the requested binary split"
        )
    x = brentq(
        lambda x: 1 - _gilliland_complement(x) - (stages - nmin) / (stages + 1), 0, 1
    )
    return (minimum + x) / (1 - x), d, b


def estimate(column, inputs):
    if column.config.condenser_type.name != "totalCondenser":
        raise ValueError("FUG requires a total condenser")
    feed = feed_state(column)
    z = feed["mole_frac_comp"]
    lk, hk = inputs.light_key, inputs.heavy_key
    if lk == hk or z.get(lk, 0) <= 0 or z.get(hk, 0) <= 0:
        raise ValueError("Select distinct keys present in the feed")
    temp, quality, k = equilibrium(column.config.property_package, feed, keys=(lk, hk))
    q = quality if inputs.q is None else inputs.q
    alpha = {i: v / k[hk] for i, v in k.items()}
    a = alpha[lk]
    if a <= 1 or any(1 <= v <= a for i, v in alpha.items() if i not in (lk, hk)):
        raise ValueError("Keys must be adjacent in decreasing volatility order")
    nmin, d, b = split(feed, alpha, lk, hk, inputs.targets.model_dump())

    theta, rmin = minimum_reflux(alpha, z, lk, q, d)
    r = inputs.reflux_ratio
    if rmin < 0 or r <= rmin:
        raise ValueError(f"Expected 0 <= minimum reflux ({rmin:g}) < reflux ratio")
    x = (r - rmin) / (r + 1)
    one_minus_y = _gilliland_complement(x)
    n = (nmin + (1 - one_minus_y)) / one_minus_y if one_minus_y else float("inf")
    if not isfinite(n) or not isfinite(one_minus_y):
        raise ValueError(
            "Gilliland stage count outside numerical domain near minimum reflux"
        )
    trays = ceil(n) - 1
    if trays < 3:
        raise ValueError("Estimate has no interior feed tray")
    ratio = (
        z[hk]
        / z[lk]
        * (b["mole_frac"][lk] / d["mole_frac"][hk]) ** 2
        * b["flow_mol_s"]
        / d["flow_mol_s"]
    ) ** 0.206
    feed_tray = max(2, min(trays - 1, 1 + round((trays - 1) * ratio / (1 + ratio))))
    return dict(
        unit_id=column.local_name,
        rev=inputs.expected_rev,
        state_seq=inputs.expected_state_seq,
        light_key=lk,
        heavy_key=hk,
        q=q,
        q_source="flash" if inputs.q is None else "specified",
        equilibrium_temperature_K=temp,
        equilibrium_pressure_Pa=feed["pressure"],
        relative_volatility=alpha,
        n_min=nmin,
        theta=theta,
        r_min=rmin,
        reflux_ratio=r,
        n_equilibrium=n,
        recommended_trays=trays,
        recommended_feed_tray=feed_tray,
        distillate=d,
        bottoms=b,
        warnings=[],
    )
