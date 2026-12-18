"""Studio worker. Rebuild from the frozen document before each forced solve."""

import os
import sys
import traceback
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from benchmarks.cases import CASES, COLUMN_FIXTURE
from benchmarks.contracts import Reply, Request, Optimization
from idaes_studio.parity.contracts import Duty, Stage, Stream


def get_worker_spec(config: dict[str, str | None]) -> dict:
    python = config.get("studio_python") or sys.executable
    available = os.access(python, os.X_OK)
    return dict(
        available=available,
        command=[python, "-m", "benchmarks.adapters.studio"] if available else None,
        cwd=str(Path(__file__).resolve().parents[2]),
        env=None,
        reason=None if available else f"Missing {python}",
    )


def document(case):
    from idaes_studio.workspace import FlowsheetDocument, load_flowsheet

    if case.id == "column":
        return load_flowsheet(COLUMN_FIXTURE.parent)
    loop = case.id == "loop"
    names = list(case.components.values())
    package = dict(
        method=case.thermo, components=names, phases="V" if loop else "VL", state="FTPx"
    )
    if case.kij is not None:
        package["bips"] = [dict(pair=names, kij=case.kij)]
    units, arcs, specs = {}, {}, []

    def unit(name, kind, **config):
        units[name] = dict(
            type_id="idaes.models.unit_models." + kind,
            config=dict(property_package={"$ref": "thermo"}, **config),
        )

    def connect(source, destination):
        arcs[f"a{len(arcs)}"] = dict(source=source, destination=destination)

    def fix(target, value):
        specs.append(dict(target=target, value=value))

    s = case.specs
    if case.id != "flash":
        unit(
            "mix",
            "mixer:Mixer",
            inlet_list=["fresh", "returning"],
            momentum_mixing_type={
                "$ref": "idaes.models.unit_models.mixer:MomentumMixingType.none"
            },
        )
        fix("mix.outlet.pressure[0]", case.feeds[0].pressure_Pa)
    for feed, port in zip(
        case.feeds,
        ["sep.inlet"] if case.id == "flash" else ["mix.fresh", "mix.returning"],
    ):
        fix(port + ".flow_mol[0]", feed.flow_mol_s)
        fix(port + ".temperature[0]", feed.temperature_K)
        fix(port + ".pressure[0]", feed.pressure_Pa)
        for cas, name in case.components.items():
            fix(f"{port}.mole_frac_comp[0,{name}]", feed.z[cas])
    if loop:
        unit("comp", "pressure_changer:Compressor")
        unit("cool", "heater:Heater")
        unit("split", "separator:Separator", outlet_list=["sales", "returning"])
        unit("valve", "heater:Heater", has_pressure_change=True)
        connect("mix.outlet", "comp.inlet")
        connect("comp.outlet", "cool.inlet")
        connect("cool.outlet", "split.inlet")
        connect("split.returning", "valve.inlet")
        connect("valve.outlet", "mix.returning")
        fix("comp.outlet.pressure[0]", s["compressor_pressure_Pa"])
        fix("comp.efficiency_isentropic[0]", s["isentropic_efficiency"])
        fix("cool.outlet.temperature[0]", s["cooler_temperature_K"])
        fix("split.split_fraction[0,sales]", s["product_fraction"])
        fix("valve.heat_duty[0]", 0)
        fix("valve.outlet.pressure[0]", s["throttle_pressure_Pa"])
    else:
        if case.id == "mixer-flash":
            unit("heat", "heater:Heater")
            connect("mix.outlet", "heat.inlet")
            connect("heat.outlet", "sep.inlet")
            fix("heat.outlet.temperature[0]", s["heater_temperature_K"])
        unit("sep", "flash:Flash", has_pressure_change=True)
        fix("sep.deltaP[0]", s["pressure_Pa"] - case.feeds[0].pressure_Pa)
        fix("sep.heat_duty[0]", s.get("duty_W", s.get("separator_duty_W")))
    return FlowsheetDocument.model_validate(
        dict(
            initialization=dict(strategy="legacy", targets=["mix", "heat", "sep"])
            if case.id == "mixer-flash"
            else {},
            version=1,
            name=case.id,
            mode="simulate",
            property_packages=dict(
                thermo=dict(
                    type_id="idaes.models.properties.modular_properties.base.generic_property:GenericParameterBlock",
                    config={"$databank": package},
                )
            ),
            units=units,
            arcs=arcs,
            specs=specs,
        )
    )


def solve(model, doc, root):
    from idaes_studio.adapters.pipeline import run_solve_pipeline
    from idaes_studio.kernel.solver_runtime import SolverRuntime

    # Initialization may itself launch many IPOPT jobs. Time only the primary solve.
    class TimedRuntime(SolverRuntime):
        elapsed_ns = None

        def primary(self, *args, **kwargs):
            start = perf_counter_ns()
            status = super().primary(*args, **kwargs)
            self.elapsed_ns = perf_counter_ns() - start
            return status

    runtime = TimedRuntime(root)
    run = run_solve_pipeline(
        model,
        runtime,
        pipeline="direct",
        initialize=doc.initialization or False,
        options=doc.solver.get("options", {}),
    )
    if run.status != "converged" or runtime.elapsed_ns is None:
        raise RuntimeError(str(run))
    return runtime.elapsed_ns, run


def results(case, fs, elapsed, run):
    from pyomo.environ import value
    from idaes_studio.distillation.profiles import extract_profile

    streams, duties, stages = [], [], []
    residuals = dict(ipopt_inf_pr=run.max_residual, iterations=run.iterations)

    def fractions(data):
        return {cas: data[name] for cas, name in case.components.items()}

    def stream(key, state, role="internal", phase=None, port=None):
        if phase:
            flow = value(port.flow_mol[0])
            z = {i: value(port.mole_frac_comp[0, i]) for i in case.components.values()}
            h = flow * value(state.enth_mol_phase[phase])
            vf = float(phase == "Vap")
        else:
            flow = value(state.flow_mol)
            z = {i: value(state.mole_frac_comp[i]) for i in case.components.values()}
            h = sum(
                value(state.get_enthalpy_flow_terms(p)) for p in state.params.phase_list
            )
            vf = value(state.phase_frac["Vap"])
        mass = flow * sum(
            x * value(state.params.get_component(i).mw) for i, x in z.items()
        )
        streams.append(
            Stream(
                source_id=key,
                tag=key,
                mapped_port=port.name if port is not None else state.name,
                role=role,
                basis=case.thermo,
                flow_mol_s=flow,
                flow_kg_s=mass,
                z=fractions(z),
                temperature_K=value(state.temperature),
                pressure_Pa=value(state.pressure),
                enthalpy_flow_W=h,
                vapor_fraction=vf,
                calculated=True,
                origins={"flow_kg_s": "composition and package MW"},
            )
        )

    def duty(name, expr, kind="heat"):
        duties.append(Duty(source_id=name, kind=kind, value_W=value(expr)))

    if case.id == "column":
        c = fs.col
        profile = extract_profile(c, status="converged")
        residuals["balances"] = profile.summary.balances.model_dump()
        stream("feed", c.feed_tray.properties_in_feed[0], "feed")
        for name, unit, port in [
            ("distillate", c.condenser, c.condenser.distillate),
            ("bottoms", c.reboiler, c.reboiler.bottoms),
        ]:
            stream(name, unit.control_volume.properties_out[0], "product", "Liq", port)
            duty(unit.local_name, unit.heat_duty[0])
        stages = [
            Stage(
                position=s.stage_index,
                temperature_K=s.temperature_K,
                x=fractions(s.x),
                y=fractions(s.y) if s.vapor_flow_mol_s else {},
                liquid_mol_s=s.liquid_flow_mol_s,
                vapor_mol_s=s.vapor_flow_mol_s,
            )
            for s in profile.stages
        ]
    elif case.id == "loop":
        stream("feed", fs.mix.fresh_state[0], "feed")
        stream("mixed", fs.mix.mixed_state[0])
        stream("compressed", fs.comp.control_volume.properties_out[0])
        stream("cooled", fs.cool.control_volume.properties_out[0])
        stream("split", fs.split.returning_state[0])
        stream("recycle", fs.valve.control_volume.properties_out[0])
        stream("product", fs.split.sales_state[0], "product")
        duty("compressor", fs.comp.work_mechanical[0], "work")
        duty("cooler", fs.cool.heat_duty[0])
    else:
        if case.id == "flash":
            stream("feed", fs.sep.control_volume.properties_in[0], "feed")
        else:
            stream("feed1", fs.mix.fresh_state[0], "feed")
            stream("feed2", fs.mix.returning_state[0], "feed")
            stream("mixed", fs.mix.mixed_state[0])
            stream("heated", fs.heat.control_volume.properties_out[0])
            duties.append(
                Duty(
                    source_id="mixer",
                    kind="heat",
                    value_W=case.specs["mixer_duty_W"],
                    origin="specified",
                )
            )
            duty("heater", fs.heat.heat_duty[0])
        for name, p, port in [
            ("liquid", "Liq", fs.sep.liq_outlet),
            ("vapor", "Vap", fs.sep.vap_outlet),
        ]:
            stream(name, fs.sep.control_volume.properties_out[0], "product", p, port)
        duty("flash" if case.id == "flash" else "separator", fs.sep.heat_duty[0])
    return Reply(
        op="solve",
        status="solved",
        elapsed_ns=elapsed,
        recalculated=True,
        streams=streams,
        duties=duties,
        stages=stages,
        residuals=residuals,
        diagnostics=run.stages,
    )


def probe(root):
    import idaes
    import pyomo
    import pyomo.environ as pyo
    from idaes_studio.adapters.pipeline import run_solve_pipeline
    from idaes_studio.kernel.solver_runtime import SolverRuntime

    runtime = SolverRuntime(root)
    if not runtime.executable:
        return Reply(
            op="probe", status="unavailable", reason="IPOPT executable missing"
        )
    m = pyo.ConcreteModel()
    m.x = pyo.Var(initialize=0)
    m.obj = pyo.Objective(expr=(m.x - 2) ** 2)
    run = run_solve_pipeline(m, runtime, mode="optimize", pipeline="direct")
    ok = run.status == "converged" and abs(m.x.value - 2) < 1e-8
    return Reply(
        op="probe",
        status="ok",
        engine_version=idaes.__version__,
        capabilities=dict(
            cases=list(CASES), ipopt=runtime.executable, pyomo=pyomo.__version__
        ),
        optimization=Optimization(
            capability="native" if ok else "unknown",
            tested=True,
            evidence=f"Studio optimize min (x-2)^2: {run.status}, x={m.x.value}",
        ),
    )


def worker(root, output):
    from idaes_studio.kernel.builder import build_model

    model = None
    for line in sys.stdin:
        request = Request.model_validate_json(line)
        op = request.op
        try:
            if op == "probe":
                reply = probe(root)
            elif op == "prepare":
                case = request.case
                if case != CASES[case.id]:
                    raise ValueError("Expected frozen case")
                doc = document(case)
                model = build_model(doc, root)
                reply = Reply(
                    op=op,
                    status="ok",
                    basis=dict(
                        thermo=case.thermo, kij=case.kij, components=case.components
                    ),
                    spec_echo=case.specs,
                    capabilities=dict(
                        pipeline="direct",
                        initialization=doc.initialization,
                        solver=doc.solver or {"name": "ipopt"},
                    ),
                )
            elif op == "solve":
                if model is None:
                    raise ValueError("prepare required")
                if request.force:
                    model = build_model(doc, root)
                reply = results(case, model.fs, *solve(model, doc, root))
            else:
                reply = Reply(op=op, status="ok")
        except Exception as exc:
            traceback.print_exc()
            reply = Reply(op=op, status="failed", reason=str(exc) or type(exc).__name__)
        print(reply.model_dump_json(), file=output, flush=True)
        if op == "close":
            return


if __name__ == "__main__":
    with os.fdopen(os.dup(1), "w") as output, TemporaryDirectory() as tmp:
        os.dup2(2, 1)
        worker(Path(tmp), output)
