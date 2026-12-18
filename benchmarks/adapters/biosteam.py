"""Ideal benzene/toluene mixing, heating and adiabatic separation."""

from importlib.metadata import version
from time import perf_counter_ns

from benchmarks.contracts import Duty, Reply, Stream
from .neqsim import python_spec, serve


def get_worker_spec(config: dict[str, str | None]) -> dict:
    return python_spec("biosteam", config)


def probe():
    import biosteam  # noqa: F401

    return Reply(
        op="probe",
        status="ok",
        engine_version=version("biosteam"),
        capabilities=dict(cases=["mixer-flash"], thermosteam=version("thermosteam")),
        optimization=dict(
            capability="unknown", evidence="System simulation only", tested=False
        ),
    )


def solve(case):
    import biosteam as bst
    import thermosteam as tmo

    bst.settings.set_thermo(tmo.Thermo(list(case.components.values())).ideal())
    feeds = [
        bst.Stream(
            None,
            units="mol/s",
            T=s.temperature_K,
            P=s.pressure_Pa,
            **{name: s.flow_mol_s * s.z[cas] for cas, name in case.components.items()},
        )
        for s in case.feeds
    ]
    mixer = bst.Mixer(None, ins=feeds)
    heater = bst.HXutility(
        None, ins=mixer.outs[0], T=case.specs["heater_temperature_K"], rigorous=True
    )
    separator = bst.Flash(None, ins=heater.outs[0], P=case.specs["pressure_Pa"], Q=0)
    system = bst.System(None, path=(mixer, heater, separator))
    start = perf_counter_ns()
    system.simulate(design_and_cost=False)
    elapsed = perf_counter_ns() - start
    streams = []
    for name, s in zip(
        ("feed1", "feed2", "mixed", "heated", "vapor", "liquid"),
        (*feeds, *mixer.outs, *heater.outs, *separator.outs),
        strict=True,
    ):
        streams.append(
            Stream(
                source_id=name,
                mapped_port=name,
                role="feed"
                if name.startswith("feed")
                else "product"
                if name in ("vapor", "liquid")
                else "internal",
                basis=case.thermo,
                temperature_K=s.T,
                pressure_Pa=s.P,
                vapor_fraction=s.vapor_fraction,
                flow_mol_s=s.F_mol / 3.6,
                flow_kg_s=s.F_mass / 3600,
                enthalpy_flow_W=s.H / 3.6,
                z=dict(zip(case.components, s.z_mol, strict=True)),
                calculated=True,
            )
        )
    return Reply(
        op="solve",
        status="solved",
        streams=streams,
        elapsed_ns=elapsed,
        recalculated=True,
        duties=[
            Duty(source_id="mixer", kind="heat", value_W=0, origin="specified"),
            Duty(source_id="heater", kind="heat", value_W=heater.Hnet / 3.6),
            Duty(source_id="separator", kind="heat", value_W=0, origin="specified"),
        ],
    )


if __name__ == "__main__":
    serve(
        probe,
        {
            "flash": "Ideal VLE lacks the specified zero-kij Peng-Robinson flash",
            "loop": "No matched PR compressor and isenthalpic recycle system",
            "column": "No matched rigorous tray model with both traffic ratios",
        },
        solve,
        settings={"mixer-flash": {"solver": "System.simulate", "design_and_cost": False}},
    )
