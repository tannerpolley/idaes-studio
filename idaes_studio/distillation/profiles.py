"""Top-to-bottom stage data and an independent external stream balance."""

from math import fsum

from pyomo.environ import value

from .contracts import Balances, ColumnInfo, ColumnSummary, Product, Profile, Stage
from .initialization import trays


def column_info(name, components, n, f, kind, temp, flags, reason=None):
    if kind != "totalCondenser":
        reason = "FUG requires a total condenser"
    return ColumnInfo(
        unit_id=name,
        components=components,
        number_of_trays=n,
        feed_tray_location=f,
        condenser_type=kind,
        temperature_spec=temp,
        **{
            k: flags.get(k, False)
            for k in (
                "has_pressure_change",
                "has_heat_transfer",
                "has_liquid_side_draw",
                "has_vapor_side_draw",
            )
        },
        fug_available=reason is None,
        fug_unavailable_reason=reason,
    )


def balances(inlet, mw, hin, outputs, duties, verified):
    """Each output is a physical stream paired with its phase enthalpy."""
    residual = {
        i: rate - fsum(p.flow_mol_s * p.mole_frac[i] for p, h in outputs)
        for i, rate in inlet.items()
    }
    mol = fsum(residual.values())
    mass = fsum(mw[i] * v for i, v in residual.items())
    hout = [p.flow_mol_s * h for p, h in outputs]
    energy = hin + fsum(duties) - fsum(hout)

    def relative(error, scale):
        return abs(error / scale) if scale else float(error != 0)

    relative_molar = relative(mol, fsum(inlet.values()))
    relative_mass = relative(mass, fsum(mw[i] * v for i, v in inlet.items()))
    relative_energy = relative(
        energy, max(abs(hin), fsum(map(abs, hout)), fsum(map(abs, duties)))
    )
    components = {
        i: relative(v, inlet[i]) if inlet[i] else None for i, v in residual.items()
    }
    passed = (
        verified
        and max(
            relative_molar,
            relative_mass,
            relative_energy,
            *(relative(v, inlet[i]) for i, v in residual.items()),
        )
        < 1e-8
    )
    return Balances(
        molar_residual_mol_s=mol,
        mass_residual_kg_s=mass,
        energy_residual_W=energy,
        component_residual_mol_s=residual,
        relative_molar=relative_molar,
        relative_mass=relative_mass,
        relative_energy=relative_energy,
        relative_component=components,
        passed=passed,
    )


def extract_profile(col, *, rev=0, state_seq=0, status="unverified", info=None):
    cfg = col.config
    feed = col.feed_tray.properties_in_feed[0]
    components = list(feed.params.component_list)
    n, f = cfg.number_of_trays, cfg.feed_tray_location
    info = info or column_info(
        col.local_name,
        components,
        n,
        f,
        cfg.condenser_type.name,
        cfg.condenser_temperature_spec.name,
        dict(cfg),
    )
    inlet = {i: value(feed.flow_mol * feed.mole_frac_comp[i]) for i in components}
    mw = {i: value(feed.params.get_component(i).mw) for i in components}
    hin = fsum(value(feed.get_enthalpy_flow_terms(p)) for p in feed.params.phase_list)
    outputs = []

    def external(port, state, phase):
        rate = value(port.flow_mol[0])
        # Port fractions can divide by the absent phase's molar flow.
        if rate == 0 or value(state.flow_mol_phase[phase]) == 0:
            rate = 0.0
            x = dict.fromkeys(components, 0.0)
        else:
            x = {i: value(port.mole_frac_comp[0, i]) for i in components}
        product = Product(
            flow_mol_s=rate,
            mole_frac=x,
            recovery={i: rate * x[i] / v if v else None for i, v in inlet.items()},
        )
        outputs.append((product, value(state.enth_mol_phase[phase]) if rate else 0.0))
        return product

    cond, reb = col.condenser, col.reboiler
    stages = []
    vapor_product = None
    for j, unit in enumerate([cond, *trays(col), reb]):
        if unit is cond or unit is reb:
            state = unit.control_volume.properties_out[0]
            pin = unit.control_volume.properties_in[0].pressure
            index = None
            if unit is cond:
                role = "condenser"
                liquid = cond.reflux
                vapor = getattr(cond, "vapor_outlet", None)
                distillate = external(cond.distillate, state, "Liq")
                if vapor is not None:
                    vapor_product = external(vapor, state, "Vap")
            else:
                role = "reboiler"
                liquid, vapor = reb.bottoms, reb.vapor_reboil
                bottoms = external(liquid, state, "Liq")
        else:
            index = j
            role = "rectification" if j < f else "feed" if j == f else "stripping"
            state = unit.properties_out[0]
            pin = unit.properties_in_liq[0].pressure
            liquid, vapor = unit.liq_out, unit.vap_out
            if cfg.has_liquid_side_draw:
                external(unit.liq_side_draw, state, "Liq")
            if cfg.has_vapor_side_draw:
                external(unit.vap_side_draw, state, "Vap")
        liquid_rate = value(liquid.flow_mol[0])
        v = value(vapor.flow_mol[0]) if vapor is not None else 0.0

        def fractions(phase, rate):
            return {
                i: value(state.mole_frac_phase_comp[phase, i], exception=False)
                if rate > 0
                else None
                for i in components
            }

        x, y = fractions("Liq", liquid_rate), fractions("Vap", v)
        k = {i: y[i] / x[i] if x[i] and y[i] is not None else None for i in components}
        stages.append(
            Stage(
                stage_index=j + 1,
                idaes_tray_index=index,
                role=role,
                temperature_K=value(state.temperature),
                pressure_Pa=value(state.pressure),
                x=x,
                y=y,
                k_values=k,
                liquid_flow_mol_s=liquid_rate,
                vapor_flow_mol_s=v,
                heat_duty_W=value(unit.heat_duty[0])
                if hasattr(unit, "heat_duty")
                else None,
                pressure_drop_Pa=value(pin - state.pressure),
            )
        )
    closure = balances(
        inlet,
        mw,
        hin,
        outputs,
        [s.heat_duty_W for s in stages if s.heat_duty_W is not None],
        status == "converged",
    )
    summary = ColumnSummary(
        reflux_ratio=value(cond.reflux_ratio),
        boilup_ratio=value(reb.boilup_ratio),
        condenser_duty_W=stages[0].heat_duty_W,
        reboiler_duty_W=stages[-1].heat_duty_W,
        distillate=distillate,
        bottoms=bottoms,
        vapor_product=vapor_product,
        balances=closure,
    )
    warnings = []
    if not closure.passed:
        warnings.append("External balances are not verified.")
        if status == "converged":
            status = "failed"
    return Profile(
        rev=rev,
        state_seq=state_seq,
        column=info,
        status=status,
        stages=stages,
        summary=summary,
        warnings=warnings,
    )
