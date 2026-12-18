"""Build only generated Studio blocks. Retain each available comparison before export."""

from .reader import LIMIT
from idaes_studio.databank import store
from idaes_studio.parity.compare import compare_streams, external_closure
from idaes_studio.parity.contracts import Duty, LiveReference, Stream
from idaes_studio.workspace import (
    Hooks,
    compute_struct_hash,
    export_python,
    load_flowsheet,
)


def _observations(model, report):
    from pyomo.environ import value
    from .thermo import LiquidWater

    components = {
        store.compound_data(k)["cas"]: k for k in report.mappings["compounds"].values()
    }
    water = LiquidWater() if report.streams[0].basis == "iapws95" else None
    streams = []
    outputs = {}
    for row in report.streams:
        port = model.fs.find_component(row.mapped_port)
        state = port.temperature[0].parent_block()
        t, p, f = [
            value(v[0]) for v in (port.temperature, port.pressure, port.flow_mol)
        ]
        for field in port.vars.values():
            for v in field.values():
                outputs[v.name] = value(v)
        phase = {
            "vap_outlet": "Vap",
            "liq_outlet": "Liq",
            "distillate": "Liq",
            "bottoms": "Liq",
        }.get(port.local_name)
        if water:
            water.check(t, p)
            z = {"7732-18-5": 1.0}
            vf = 0.0
            mass = f * water.mw
        else:
            z = {cas: value(port.mole_frac_comp[0, k]) for cas, k in components.items()}
            vf = float(phase == "Vap") if phase else value(state.phase_frac["Vap"])
            mass = f * sum(
                x * value(model.fs.thermo.get_component(components[cas]).mw)
                for cas, x in z.items()
            )
        streams.append(
            Stream(
                source_id=row.source_id,
                tag=row.tag,
                role=row.role,
                basis=row.basis,
                mapped_port=row.mapped_port,
                calculated=True,
                z=z,
                temperature_K=t,
                pressure_Pa=p,
                flow_mol_s=f,
                flow_kg_s=mass,
                vapor_fraction=vf,
                enthalpy_flow_W=f
                * value(state.enth_mol_phase[phase] if phase else state.enth_mol),
                origins={
                    "flow_kg_s": "package MW",
                    "vapor_fraction": "liquid domain"
                    if water
                    else "outlet phase"
                    if phase
                    else "phase fraction",
                },
            )
        )
    duties = []
    for unit in report.units:
        kind = unit.type_id.split(".")[-1]
        if kind in ("Heater", "Cooler"):
            ends = [("", model.fs.component(unit.mapped_id))]
        elif kind == "DistillationColumn":
            from idaes_studio.distillation.profiles import extract_profile

            column = model.fs.component(unit.mapped_id)
            profile = extract_profile(column, status="converged")
            report.mappings.setdefault("columns", {})[unit.source_id] = (
                profile.model_dump(mode="json")
            )
            ends = [(":C", column.condenser), (":R", column.reboiler)]
        else:
            continue
        for suffix, block in ends:
            heat = block.heat_duty[0]
            outputs[heat.name] = value(heat)
            duties.append(
                Duty(
                    source_id=unit.source_id + suffix, kind="heat", value_W=value(heat)
                )
            )
    return streams, duties, outputs


def _compare(report, actual, duties, live=None):
    refs = live.streams if live else report.streams
    heat = live.duties if live else report.duties
    result = compare_streams(
        refs,
        actual,
        reference_kind="live" if live else "saved",
        reference_engine="DWSIM " + live.engine_version if live else "DWSIM",
        actual_engine="IDAES Studio",
        reference_duties=heat,
        actual_duties=duties,
    )
    result.reference_closure = external_closure(refs, heat)
    result.actual_closure = external_closure(
        actual,
        duties,
        studio_column=bool(report.mappings.get("columns")),
        verified=True,
    )
    report.comparisons.append(result)


def _live(path, report):
    if not path.is_file():
        raise ValueError("Expected a regular live reference file")
    with path.open("rb") as f:
        data = f.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise ValueError("Oversized live reference")
    live = LiveReference.model_validate_json(data)
    if live.source_sha256 != report.source_sha256:
        raise ValueError("Live reference SHA-256 mismatch")
    for rows, expected in (
        (live.streams, report.streams),
        (live.duties, report.duties),
    ):
        if sorted(x.source_id for x in rows) != sorted(x.source_id for x in expected):
            raise ValueError("Live reference object IDs mismatch")
    # Automation3 emits the native package type. Normalize only the exact
    # checked mapping for this file. Keep other bases visibly unmatched.
    package = report.mappings["property_package"]["type"].split(".")[-1]
    saved = {row.source_id: row for row in report.streams}
    for row in live.streams:
        source = saved[row.source_id]
        row.mapped_port = source.mapped_port
        if row.basis == package:
            row.origins["basis"] = row.basis
            row.basis = source.basis
    report.diagnostics.extend(live.diagnostics)
    return live


def validate(project, report, reference):
    from idaes.core.util.model_statistics import degrees_of_freedom
    from pyomo.util.check_units import assert_units_consistent
    from idaes_studio.adapters.pipeline import run_solve_pipeline
    from idaes_studio.kernel.builder import build_model
    from idaes_studio.kernel.solver_runtime import SolverRuntime

    doc = load_flowsheet(project)
    model = build_model(doc, project, hooks=Hooks())
    dof = degrees_of_freedom(model)
    report.mappings["degrees_of_freedom"] = dof
    if dof:
        raise ValueError(f"Expected zero degrees of freedom, found {dof}")
    assert_units_consistent(model)
    runtime = SolverRuntime(project)
    # As in standalone codegen, keep the full NL system. Linear presolve can
    # eliminate Helmholtz heater balances and return zero duties (Tutorial 02).
    for pipeline in ("direct", "guided"):
        run = run_solve_pipeline(
            model,
            runtime,
            pipeline=pipeline,
            require_duals=True,
            initialize=doc.initialization,
            options=doc.solver["options"],
            struct_hash=compute_struct_hash(doc),
        )
        report.mappings[pipeline] = run.model_dump(mode="json")
        if run.status == "converged":
            break
        if run.status not in ("failed", "infeasible"):
            break
    if run.status != "converged":
        raise RuntimeError(
            f"Solve {run.status}: {run.error or run.termination_condition}"
        )
    actual, duties, outputs = _observations(model, report)
    _compare(report, actual, duties)
    if reference:
        _compare(report, actual, duties, _live(reference, report))
    result = export_python(project, verify=True, reference_values=outputs)
    report.mappings["export"] = result.model_dump(mode="json")
    if not result.verified:
        raise ValueError("Standalone export verification failed")
    if (
        any(
            not p["summary"]["balances"]["passed"]
            for p in report.mappings.get("columns", {}).values()
        )
        or report.comparisons[0].actual_closure.passed is False
    ):
        raise ValueError("Studio column balance verification failed")
