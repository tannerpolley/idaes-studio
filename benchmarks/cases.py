"""Frozen #7 SI inputs. The Studio column adapter loads COLUMN_FIXTURE directly."""

from pathlib import Path
from idaes_studio.parity.contracts import Stream
from .contracts import Case

COLUMN_FIXTURE = (
    Path(__file__).resolve().parents[1]
    / "idaes_studio/tests/distillation/flowsheet.yaml"
)
BT = {"71-43-2": "benzene", "108-88-3": "toluene"}
ME = {"74-82-8": "methane", "74-84-0": "ethane"}


def _feed(
    components, thermo, flow, temperature, fractions, pressure=101325, name="feed"
):
    return Stream(
        source_id=name,
        role="feed",
        basis=thermo,
        flow_mol_s=flow,
        temperature_K=temperature,
        pressure_Pa=pressure,
        z=dict(zip(components, fractions, strict=True)),
    )


CASES = {
    "flash": Case(
        id="flash",
        components=BT,
        thermo="peng_robinson",
        kij=0,
        feeds=[_feed(BT, "peng_robinson", 40, 380, (0.5, 0.5), 202650)],
        specs=dict(pressure_Pa=101325, duty_W=0, equilibrium="VL"),
        checks=dict(both_phases=True),
    ),
    "loop": Case(
        id="loop",
        components=ME,
        thermo="peng_robinson",
        kij=0,
        feeds=[_feed(ME, "peng_robinson", 10, 300, (0.8, 0.2))],
        specs=dict(
            mix_return=True,
            compressor_pressure_Pa=202650,
            isentropic_efficiency=0.8,
            cooler_temperature_K=310,
            product_fraction=0.75,
            recycle_fraction=0.25,
            throttle_pressure_Pa=101325,
            throttle="isenthalpic",
        ),
        checks=dict(product_mol_s=10, recycle_mol_s=10 / 3),
    ),
    "column": Case(
        id="column",
        components=BT,
        thermo="ideal",
        fixture="idaes_studio/tests/distillation/flowsheet.yaml",
        feeds=[_feed(BT, "ideal", 40, 368, (0.5, 0.5))],
        specs=dict(
            pressure_Pa=101325,
            trays=10,
            feed_tray=5,
            condenser="total_bubble_point",
            reboiler="kettle",
            reflux_ratio=1.4,
            boilup_ratio=1.3,
            dwsim_method="Raoult",
            positions=12,
            feed_position=6,
        ),
        checks=dict(
            traffic_ratios=["L/D", "V/B"],
            studio_endpoints=dict(
                top_K=355.520,
                bottom_K=377.317,
                distillate_mol_s=19.100,
                bottoms_mol_s=20.900,
                abs_tol=0.001,
            ),
            studio_closure_lt=1e-8,
            profiles=["temperature_K", "x", "y"],
        ),
    ),
    "mixer-flash": Case(
        id="mixer-flash",
        components=BT,
        thermo="ideal",
        feeds=[
            _feed(BT, "ideal", 20, 300, (0.8, 0.2), name="feed1"),
            _feed(BT, "ideal", 20, 340, (0.2, 0.8), name="feed2"),
        ],
        specs=dict(
            pressure_Pa=101325,
            mixer_duty_W=0,
            heater_temperature_K=368,
            separator_duty_W=0,
            equilibrium="VL",
        ),
        checks=dict(mixed_z_benzene=0.5, both_phases=True),
    ),
}
