"""NeqSim PR cases and dependency-free pipe handling for optional workers."""

import os
import shutil
import sys
import traceback
from pathlib import Path
from time import perf_counter_ns

from benchmarks.cases import CASES
from benchmarks.contracts import Duty, Reply, Request, Stream

FLOW_TOLERANCE = 1e-8
ROOT = Path(__file__).resolve().parents[2]


def python_spec(engine, config):
    python = config.get("benchmark_python") or str(ROOT / ".venv-benchmarks/bin/python")
    executable = shutil.which(python)
    return dict(
        available=bool(executable),
        command=[os.path.abspath(executable), "-m", "benchmarks.adapters." + engine]
        if executable
        else None,
        cwd=str(ROOT),
        env=None,
        reason=None if executable else f"Benchmark interpreter missing: {python}",
    )


def get_worker_spec(config: dict[str, str | None]) -> dict:
    return python_spec("neqsim", config)


def serve(probe, unsupported, solve, settings=None):
    # Redirect fd 1 before loading native libraries, including Java System.out.
    output = os.fdopen(os.dup(1), "w")
    os.dup2(2, 1)
    prepared = None
    info = None
    for line in sys.stdin:
        op = "probe"
        try:
            request = Request.model_validate_json(line)
            op = request.op
            if op == "prepare":
                prepared = None
            if op == "close":
                reply = Reply(op=op, status="ok")
            else:
                if info is None:
                    try:
                        info = probe()
                    except (ImportError, FileNotFoundError) as exc:
                        info = Reply(op="probe", status="unavailable", reason=str(exc))
                if op == "probe":
                    reply = info
                elif info.status != "ok":
                    reply = Reply(op=op, status=info.status, reason=info.reason)
                elif op == "prepare":
                    case = request.case
                    if case.id in unsupported:
                        reply = Reply(
                            op=op, status="unsupported", reason=unsupported[case.id]
                        )
                    elif case != CASES[case.id]:
                        reply = Reply(
                            op=op,
                            status="unsupported",
                            reason="Only the frozen SI case is implemented",
                        )
                    else:
                        prepared = CASES[case.id]
                        reply = Reply(
                            op=op,
                            status="ok",
                            basis=dict(
                                thermo=case.thermo,
                                kij=case.kij,
                                components=case.components,
                            ),
                            spec_echo=case.specs,
                            capabilities=(settings or {}).get(case.id, {}),
                        )
                elif prepared is None:
                    reply = Reply(
                        op=op, status="failed", reason="Prepare a supported case first"
                    )
                else:
                    # Every request, including force, builds a fresh flowsheet.
                    reply = solve(prepared)
        except Exception as exc:
            traceback.print_exc()
            reply = Reply(op=op, status="failed", reason=f"{type(exc).__name__}: {exc}")
        print(reply.model_dump_json(), file=output, flush=True)
        if op == "close":
            break


def probe():
    from importlib.metadata import version
    import jpype
    import neqsim  # noqa: F401

    return Reply(
        op="probe",
        status="ok",
        engine_version=version("neqsim"),
        capabilities=dict(
            cases=["flash", "loop"],
            java=str(jpype.java.lang.System.getProperty("java.version")),
        ),
        optimization=dict(
            capability="unknown", evidence="ProcessSystem simulation only", tested=False
        ),
    )


def solve(case, *, flow_tolerance=FLOW_TOLERANCE):
    from neqsim import jneqsim as j

    e = j.process.equipment
    process = j.process.processmodel.ProcessSystem()
    feed = case.feeds[0]
    specs = case.specs
    fluid = j.thermo.system.SystemPrEos(feed.temperature_K, feed.pressure_Pa / 1e5)
    for cas, name in case.components.items():
        fluid.addComponent(name, feed.flow_mol_s * feed.z[cas])
    fluid.setMixingRule(1)  # classic without binary interaction parameters
    if fluid.getPhase(0).getMixingRule().getBinaryInteractionParameter(0, 1) != 0:
        raise ValueError("PR interaction parameter is not zero")
    inlet = e.stream.Stream("feed", fluid)
    process.add(inlet)
    streams = {"feed": inlet}
    if case.id == "flash":
        valve = e.valve.ThrottlingValve("valve", inlet)
        valve.setOutletPressure(specs["pressure_Pa"] / 1e5)
        separator = e.separator.Separator("flash", valve.getOutletStream())
        process.add(valve)
        process.add(separator)
        products = {
            "vapor": separator.getGasOutStream(),
            "liquid": separator.getLiquidOutStream(),
        }
    else:
        tear = e.stream.Stream("return", fluid.clone())
        mixer = e.mixer.Mixer("mixer")
        mixer.addStream(inlet)
        mixer.addStream(tear)
        compressor = e.compressor.Compressor("compressor", mixer.getOutletStream())
        compressor.setOutletPressure(specs["compressor_pressure_Pa"] / 1e5)
        compressor.setIsentropicEfficiency(specs["isentropic_efficiency"])
        cooler = e.heatexchanger.Cooler("cooler", compressor.getOutletStream())
        cooler.setOutletTemperature(float(specs["cooler_temperature_K"]))
        splitter = e.splitter.Splitter("splitter", cooler.getOutletStream(), 2)
        splitter.setSplitFactors([specs["product_fraction"], specs["recycle_fraction"]])
        valve = e.valve.ThrottlingValve("valve", splitter.getSplitStream(1))
        valve.setOutletPressure(specs["throttle_pressure_Pa"] / 1e5)
        recycle = e.util.Recycle("recycle")
        recycle.addStream(valve.getOutletStream())
        recycle.setOutletStream(tear)
        # The default 0.01 kg/s accepts a 3.125% product flow error here.
        recycle.setFlowTolerance(flow_tolerance)
        for unit in (mixer, compressor, cooler, splitter, valve, recycle):
            process.add(unit)
        streams.update(
            mixed=mixer.getOutletStream(),
            compressed=compressor.getOutletStream(),
            cooled=cooler.getOutletStream(),
            split=splitter.getSplitStream(1),
            recycle=valve.getOutletStream(),
        )
        products = {"product": splitter.getSplitStream(0)}
    start = perf_counter_ns()
    process.run()
    elapsed = perf_counter_ns() - start
    results = []
    for name, stream in (streams | products).items():
        f = stream.getFluid()
        results.append(
            Stream(
                source_id=name,
                mapped_port=name,
                role="product"
                if name in products
                else "feed"
                if name == "feed"
                else "internal",
                basis=case.thermo,
                temperature_K=f.getTemperature(),
                pressure_Pa=f.getPressure() * 1e5,
                flow_mol_s=f.getFlowRate("mol/sec"),
                flow_kg_s=f.getFlowRate("kg/sec"),
                vapor_fraction=f.getPhaseFraction("gas", "mole")
                if f.hasPhaseType("gas")
                else 0.0,
                z={
                    cas: f.getComponent(comp).getz()
                    for cas, comp in case.components.items()
                },
                enthalpy_flow_W=f.getEnthalpy(),
                calculated=True,
            )
        )
    duties = (
        [Duty(source_id="flash", kind="heat", value_W=0, origin="specified")]
        if case.id == "flash"
        else [
            Duty(source_id="compressor", kind="work", value_W=compressor.getPower()),
            Duty(source_id="cooler", kind="heat", value_W=cooler.getDuty()),
        ]
    )
    ok = process.solved()
    return Reply(
        op="solve",
        status="solved" if ok else "failed",
        reason="" if ok else "ProcessSystem did not converge",
        streams=results,
        duties=duties,
        elapsed_ns=elapsed,
        recalculated=True,
    )


if __name__ == "__main__":
    serve(
        probe,
        {
            "column": "No matched rigorous ideal tray model with both traffic ratios",
            "mixer-flash": "PR does not match the required ideal Raoult VLE",
        },
        solve,
        settings={
            "flash": {"solver": "ProcessSystem defaults"},
            "loop": {"solver": "ProcessSystem", "recycle_flow_tolerance": FLOW_TOLERANCE},
        },
    )
