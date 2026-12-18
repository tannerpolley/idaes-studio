"""Independent, untimed property probes and solve refinements for issue 7.

Run with the corresponding interpreter as python -m benchmarks.verify
{studio,dwsim,optional} RUN_DIR after the full benchmark. These are sensitivity
checks, never fitted bounds on product agreement.
"""

import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from .cases import CASES
from .contracts import BenchmarkRun, Reply, Request
from idaes_studio.parity.compare import compare_streams


def dwsim():
    from .adapters.dwsim import get_worker_spec

    spec = get_worker_spec({})
    if not spec["available"]:
        raise RuntimeError(spec["reason"])
    requests = [
        req
        for case in CASES.values()
        for req in (Request(op="prepare", case=case), Request(op="solve"))
    ] + [Request(op="close")]
    proc = subprocess.run(
        [*spec["command"], "--refine"],
        input="".join(r.model_dump_json() + "\n" for r in requests),
        cwd=spec["cwd"],
        env=os.environ | spec["env"],
        text=True,
        stdout=subprocess.PIPE,
        timeout=720,
        check=True,
    )
    for req, line in zip(requests, proc.stdout.splitlines(), strict=True):
        reply = Reply.model_validate_json(line)
        if reply.op != req.op or reply.status not in ("solved", "ok"):
            raise RuntimeError(reply.reason)
        if req.op == "prepare":
            case = req.case
        elif req.op == "solve":
            yield "dwsim", case.id, reply, reply.residuals.pop("properties")


def studio():
    from pyomo.environ import value
    from .adapters.studio import document, solve, results
    from idaes_studio.kernel.builder import build_model

    for case in CASES.values():
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            doc = document(case)
            model = build_model(doc, root)
            fs = model.fs
            solve(model, doc, root)
            doc.initialization = {}
            doc.solver["options"] = dict(
                tol=1e-11 if case.id == "column" else 1e-9,
                constr_viol_tol=1e-10 if case.id == "column" else 1e-6,
                bound_push=1e-10,
                bound_frac=1e-10,
            )
            reply = results(case, fs, *solve(model, doc, root))
            # Probe the actual package after extracting the solution. Fix both
            # phase compositions at the same z to isolate the fugacity basis.
            loop = case.id == "loop"
            if case.id == "column":
                state = fs.col.feed_tray.properties_in_feed[0]
            elif loop:
                state = fs.mix.fresh_state[0]
            else:
                state = fs.sep.control_volume.properties_in[0]
            names = list(case.components.values())
            for phase in (() if loop else state.params.phase_list):
                for i in names:
                    state.mole_frac_phase_comp[phase, i].set_value(0.5)
            properties = {
                "MW_g_mol": [
                    1000 * value(state.params.get_component(i).mw) for i in names
                ]
            }
            if loop:
                h = value(state.enth_mol_phase["Vap"])
                state.temperature.set_value(360)
                state.pressure.set_value(202650)
                properties["delta_h_J_mol"] = value(state.enth_mol_phase["Vap"]) - h
            else:
                state.pressure.set_value(101325)
                psat = []
                for t in (355, 368, 377):
                    state.temperature.set_value(t)
                    psat.append([value(state.pressure_sat_comp[i]) for i in names])
                state.temperature.set_value(368)
                properties["Psat_Pa"] = psat
                properties["K"] = [
                    value(
                        state.fug_phase_comp["Liq", i] / state.fug_phase_comp["Vap", i]
                    )
                    for i in names
                ]
                properties["delta_h_J_mol"] = value(
                    state.enth_mol_phase["Vap"] - state.enth_mol_phase["Liq"]
                )
                flash = case.id == "flash"
                state.temperature.set_value(365 if flash else 300)
                low = value(state.enth_mol_phase["Liq"])
                state.temperature.set_value(380 if flash else 340)
                state.pressure.set_value(202650 if flash else 101325)
                properties["liquid_rise_J_mol"] = (
                    value(state.enth_mol_phase["Liq"]) - low
                )
                if reply.stages:
                    properties["stage_Psat_Pa"] = []
                    for stage in reply.stages:
                        state.temperature.set_value(stage.temperature_K)
                        properties["stage_Psat_Pa"].append(
                            [value(state.pressure_sat_comp[i]) for i in names]
                        )
            reply.residuals["settings"] = doc.solver["options"]
            yield "studio", case.id, reply, properties


def optional():
    from neqsim import jneqsim as j
    from .adapters import neqsim, biosteam

    for key in ("flash", "loop"):
        case = CASES[key]
        fluid = j.thermo.system.SystemPrEos(368.0, 1.01325)
        for cas, name in case.components.items():
            fluid.addComponent(name, case.feeds[0].z[cas])
        fluid.setMixingRule(1)
        fluid.init(0)
        fluid.setNumberOfPhases(2)
        fluid.setBeta(0.5)
        fluid.init(3)
        gas, liquid = (fluid.getPhase(i) for i in range(2))
        props = {
            "MW_g_mol": [gas.getComponent(i).getMolarMass() * 1000 for i in range(2)]
        }

        def h(t, p, index):
            fluid.setTemperature(float(t))
            fluid.setPressure(p / 1e5)
            fluid.init(3)
            return fluid.getPhase(index).getEnthalpy("J/mol")

        if key == "loop":
            props["delta_h_J_mol"] = h(360, 202650, 0) - h(300, 101325, 0)
            tol = 1e-10
            reply = neqsim.solve(case, flow_tolerance=tol)
            reply.residuals["settings"] = dict(recycle_flow_tolerance=tol)
        else:
            props["K"] = [
                liquid.getComponent(i).getFugacityCoefficient()
                / gas.getComponent(i).getFugacityCoefficient()
                for i in range(2)
            ]
            props["delta_h_J_mol"] = h(368, 101325, 0) - h(368, 101325, 1)
            props["liquid_rise_J_mol"] = h(380, 202650, 1) - h(365, 101325, 1)
            # ProcessSystem does not expose a PH tolerance on its valve.
            # Recheck that operation directly with the native PH flash.
            fluid.setTemperature(380.0)
            fluid.setPressure(2.0265)
            ops = j.thermodynamicoperations.ThermodynamicOperations(fluid)
            ops.TPflash()
            fluid.init(3)
            hin = fluid.getEnthalpy()
            fluid.setPressure(1.01325)
            tol = 1e-11
            ops.PHflash(hin, 0, tol)
            fluid.init(3)
            props["native_PH"] = dict(
                single_residual_tolerance=tol,
                temperature_K=fluid.getTemperature(),
                vapor_mol_s=40 * fluid.getPhaseFraction("gas", "mole"),
                delta_h_J_mol=fluid.getEnthalpy() - hin,
            )
            reply = None
        yield "neqsim", key, reply, props

    import thermosteam as tmo
    from thermosteam.equilibrium import VLE

    VLE.H_hat_tol = 1e-11
    key = "mixer-flash"
    reply = biosteam.solve(CASES[key])
    reply.residuals["settings"] = dict(H_hat_tol=VLE.H_hat_tol)
    chems = tmo.settings.chemicals

    def h(phase, t):
        return (
            tmo.Stream(
                None,
                units="mol/s",
                benzene=0.5,
                toluene=0.5,
                T=t,
                P=101325,
                phase=phase,
            ).H
            / 3.6
        )

    psat = [[c.Psat(t) for c in chems] for t in (355, 368, 377)]
    yield (
        "biosteam",
        key,
        reply,
        dict(
            MW_g_mol=list(chems.MW),
            Psat_Pa=psat,
            K=[p / 101325 for p in psat[1]],
            delta_h_J_mol=h("g", 368) - h("l", 368),
            liquid_rise_J_mol=h("l", 340) - h("l", 300),
        ),
    )


def equilibrium_checks(case, props, stages):
    """Binary Raoult lever rule at feed conditions and native stage VLE residuals."""
    a, b = props["K"]
    x = (1 - b) / (a - b)
    y = a * x
    out = {"x_benzene": x, "y_benzene": y, "feed_vapor_fraction": (0.5 - x) / (y - x)}
    if stages:
        residuals = []
        for s, psat in zip(stages, props["stage_Psat_Pa"], strict=True):
            yi = {
                i: s.x[i] * p / case.specs["pressure_Pa"]
                for i, p in zip(case.components, psat, strict=True)
            }
            residuals.append(
                dict(
                    position=s.position,
                    bubble=sum(yi.values()) - 1,
                    y_minus_Kx={i: s.y[i] - v for i, v in yi.items()}
                    if s.position != 1
                    else {},
                )
            )
        out["stage_residuals"] = residuals
    return out


def refinement(cell, tight, props):
    """Only compare a refined solution with its own baseline, never another engine."""
    base = cell.solve
    if tight is None:
        vapor = next(s for s in base.streams if s.source_id == "vapor")
        ph = props["native_PH"]
        return dict(
            temperature_K=abs(ph["temperature_K"] - vapor.temperature_K),
            flow_mol_s=abs(ph["vapor_mol_s"] - vapor.flow_mol_s),
        )
    if tight.status != "solved":
        raise RuntimeError(tight.reason)
    diff = compare_streams(
        base.streams,
        tight.streams,
        reference_kind="benchmark",
        reference_engine=cell.engine,
        actual_engine=cell.engine,
        reference_duties=base.duties,
        actual_duties=tight.duties,
        reference_stages=base.stages,
        actual_stages=tight.stages,
    )
    maxima = {}

    def record(name, field):
        if field.abs_delta is None:
            raise ValueError(f"Cannot compare {name}: {field.verdict}")
        maxima[name] = max(maxima.get(name, 0), field.abs_delta)

    for row in (diff.feeds | diff.predictions).values():
        for key, field in row.fields.items():
            record(key, field)
    for key, field in diff.duties.items():
        record(key + "_W", field)
    for row in diff.stages.values():
        for key, field in row.items():
            record("stage_" + key, field)
    return maxima


def main(engine, out):
    baseline = BenchmarkRun.model_validate_json(
        (out / "benchmark-run.json").read_bytes()
    )
    results = {}
    for name, key, reply, props in {
        "studio": studio,
        "dwsim": dwsim,
        "optional": optional,
    }[engine]():
        case = CASES[key]
        cell = next(c for c in baseline.cells if c.engine == name and c.case == key)
        evidence = dict(properties=props, solve=reply.model_dump() if reply else None)
        if case.thermo == "ideal":
            evidence["raoult"] = equilibrium_checks(case, props, reply.stages)
        evidence["max_abs_change"] = refinement(cell, reply, props)
        results[f"{key}/{name}"] = evidence
        (out / f"verification-{engine}.json").write_text(
            json.dumps(
                dict(
                    version=1,
                    baseline_git_revision=baseline.manifest.git_revision,
                    basis=dict(
                        components="Case order, MW in g/mol. PR kij=0.",
                        BT="x=y=(0.5,0.5), K=fL/fV and hV-hL at 368 K, 101325 Pa. Psat at 355, 368, 377 K. PR uses fugacity, not Psat.",
                        liquid_rise="PR 365 K 101325 Pa to 380 K 202650 Pa. Ideal 300 to 340 K at 101325 Pa.",
                        loop="80:20 methane:ethane gas, 300 K 101325 Pa to 360 K 202650 Pa.",
                        interpretation="Sensitivity only. Compare full-precision SI values without display rounding. No fitted agreement limits.",
                    ),
                    results=results,
                ),
                indent=2,
                allow_nan=False,
            )
            + "\n"
        )


if __name__ == "__main__":
    main(sys.argv[1], Path(sys.argv[2]))
