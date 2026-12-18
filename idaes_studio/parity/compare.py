"""Screening only. A target hit does not establish model agreement."""

from math import fsum
from pydantic import TypeAdapter

from .contracts import (
    Closure,
    FieldComparison,
    Observation,
    ParityReport,
    StreamComparison,
)

_UNITS = {
    "temperature_K": "K",
    "pressure_Pa": "Pa",
    "vapor_fraction": "1",
    "flow_mol_s": "mol/s",
    "flow_kg_s": "kg/s",
}
_ABSOLUTE = {"K": 0.1, "Pa": 100.0, "1": 0.001}
_OBS = TypeAdapter(Observation)


def compare_field(
    reference, actual, unit, *, scale=None, matched=True, origin="reported"
):
    """Absolute SI limit, including for relative targets. Deltas are actual minus reference."""
    r, a = map(_OBS.validate_python, (reference, actual))
    data = dict(reference=r, actual=a, unit=unit, origin=origin)
    if isinstance(r, str) or isinstance(a, str):
        return FieldComparison(**data, verdict="nonfinite")
    if r is None or a is None:
        return FieldComparison(**data, verdict="missing")
    if not matched:
        return FieldComparison(**data, verdict="unmatched_basis")
    error = abs(a - r)
    data.update(
        signed_delta=a - r, abs_delta=error, rel_delta=error / abs(r) if r else None
    )
    if unit in _ABSOLUTE:
        limit = _ABSOLUTE[unit]
    elif unit in ("W", "mol/s", "kg/s"):
        if not r and (scale is None or scale <= 0):
            return FieldComparison(**data, verdict="missing_scale")
        limit = 0.001 * (abs(r) or scale)
    else:
        raise ValueError(f"No screening target for {unit}")
    return FieldComparison(
        **data,
        limit=limit,
        verdict="within_target" if r - limit <= a <= r + limit else "target_miss",
    )


def _index(records, key):
    result = {}
    for item in records:
        name = getattr(item, key)
        if name in result:
            raise ValueError(f"Duplicate {key}: {name}")
        result[name] = item
    return result


def _total(values):
    values = list(values)
    return (
        fsum(values)
        if values and all(isinstance(v, (float, int)) for v in values)
        else None
    )


def _fields(s):
    if not s:
        return {}
    return {
        **{k: getattr(s, k) for k in _UNITS},
        **{f"z:{cas}": v for cas, v in s.z.items()},
    }


def _stage_fields(s):
    if not s:
        return {}
    return {
        "temperature_K": s.temperature_K,
        **{
            f"{phase}:{cas}": v
            for phase in ("x", "y")
            for cas, v in getattr(s, phase).items()
        },
    }


def compare_streams(
    reference,
    actual,
    *,
    reference_kind,
    reference_engine,
    actual_engine,
    reference_duties=(),
    actual_duties=(),
    reference_stages=(),
    actual_stages=(),
    matched=True,
):
    """Join on source ID, never display order. Supply comparable normalized basis names."""
    refs, acts = (_index(rows, "source_id") for rows in (reference, actual))
    scales = {
        k: _total(getattr(s, k) for s in refs.values() if s.role == "feed")
        for k in ("flow_mol_s", "flow_kg_s")
    }
    report = ParityReport(
        reference_kind=reference_kind,
        reference_engine=reference_engine,
        actual_engine=actual_engine,
        feeds={},
        predictions={},
    )
    for key in sorted(refs.keys() | acts.keys()):
        r, a = refs.get(key), acts.get(key)
        left, right = _fields(r), _fields(a)
        same = matched and r and a and r.basis == a.basis and r.role == a.role
        fields = {}
        for name in sorted(left.keys() | right.keys()):
            origins = [
                s.origins.get(name, "reported") if s else "missing" for s in (r, a)
            ]
            fields[name] = compare_field(
                left.get(name),
                right.get(name),
                _UNITS.get(name, "1"),
                scale=scales.get(name),
                matched=same,
                origin=" / ".join(origins),
            )
        group = report.feeds if (r or a).role == "feed" else report.predictions
        group[key] = StreamComparison(reference=r, actual=a, fields=fields)
    rd, ad = (_index(rows, "source_id") for rows in (reference_duties, actual_duties))
    total = _total(
        abs(d.value_W) if isinstance(d.value_W, float) else None for d in rd.values()
    )
    for key in sorted(rd.keys() | ad.keys()):
        r, a = rd.get(key), ad.get(key)
        report.duties[key] = compare_field(
            r and r.value_W,
            a and a.value_W,
            "W",
            scale=total,
            matched=matched and r and a and r.kind == a.kind,
            origin=(r or a).origin,
        )
    rs, ast = (_index(rows, "position") for rows in (reference_stages, actual_stages))
    for pos in sorted(rs.keys() | ast.keys()):
        left, right = _stage_fields(rs.get(pos)), _stage_fields(ast.get(pos))
        report.stages[pos] = {
            k: compare_field(
                left.get(k), right.get(k), _UNITS.get(k, "1"), matched=matched
            )
            for k in sorted(left.keys() | right.keys())
        }
    return report


def _balance(inlets, outlets, duties=()):
    incoming, outgoing = _total(inlets), _total(outlets)
    heat = _total(duties) if duties else 0.0
    if None in (incoming, outgoing, heat):
        return None, None
    residual = incoming + heat - outgoing
    # distillation.profiles.balances uses net inlet and gross outlet/duty magnitudes.
    scale = abs(incoming)
    if duties:
        scale = max(scale, fsum(map(abs, outlets)), fsum(map(abs, duties)))
    return residual, abs(residual / scale) if scale else float(residual != 0)


def external_closure(streams, duties=(), *, studio_column=False, verified=False):
    """Use measured mass and engine-local enthalpy rates. Positive Q/W enter the boundary."""
    rows = _index(streams, "source_id").values()
    feeds = [s for s in rows if s.role == "feed"]
    products = [s for s in rows if s.role == "product"]

    def rates(fn):
        return [[fn(s) for s in group] for group in (feeds, products)]

    mol, rmol = _balance(*rates(lambda s: s.flow_mol_s))
    mass, rmass = _balance(*rates(lambda s: s.flow_kg_s))
    power = [d.value_W for d in _index(duties, "source_id").values()]
    energy, renergy = _balance(*rates(lambda s: s.enthalpy_flow_W), power or [0.0])
    components, relative = {}, {}
    checks = [rmol, rmass, renergy]
    for cas in sorted({c for s in feeds + products for c in s.z}):

        def component(s):
            z = s.z.get(cas)
            if s.flow_mol_s == 0:
                return 0.0
            if isinstance(z, float) and isinstance(s.flow_mol_s, float):
                return s.flow_mol_s * z

        ins, outs = rates(component)
        components[cas], error = _balance(ins, outs)
        relative[cas] = error if _total(ins) else None
        checks.append(error)
    passed = None
    if studio_column:
        passed = bool(
            verified and components and None not in checks and max(checks) < 1e-8
        )
    return Closure(
        molar_residual_mol_s=mol,
        mass_residual_kg_s=mass,
        energy_residual_W=energy,
        component_residual_mol_s=components,
        relative_molar=rmol,
        relative_mass=rmass,
        relative_energy=renergy,
        relative_component=relative,
        passed=passed,
    )
