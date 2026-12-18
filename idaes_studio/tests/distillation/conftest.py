"""Reference mixtures and specifications from the Track 4 design."""

from pathlib import Path
import pytest

from idaes_studio.distillation.contracts import FugInput, ENUM
from idaes_studio.workspace import FlowsheetDocument, load_flowsheet


def document(variant="binary"):
    data = load_flowsheet(Path(__file__).parent).model_dump()
    cfg = data["units"]["col"]["config"]
    specs = data["specs"]

    def fix(k, v):
        specs.append(dict(target="col." + k, value=v))

    if variant == "ternary":
        # IPOPT otherwise stops at its looser acceptable tolerance with a
        # 7.7e-7 scaled violation and 0.075 W of external energy imbalance.
        data["solver"]["options"]["acceptable_tol"] = data["solver"]["options"][
            "constr_viol_tol"
        ]
        data["property_packages"]["thermo"]["config"]["$databank"]["components"].append(
            "ethanol"
        )
        specs[1]["value"] = 366
        specs[3]["value"] = specs[4]["value"] = 0.45
        fix("feed.mole_frac_comp[0,ethanol]", 0.10)
    if variant in ("product", "product_auto"):
        cfg["product_specs"] = [
            dict(
                kind="purity",
                product="distillate",
                component="benzene",
                value=0.88,
                replaces="reflux_ratio",
            ),
            dict(
                kind="recovery",
                product="bottoms",
                component="toluene",
                value=0.89,
                replaces="boilup_ratio",
            ),
        ]
        data["specs"] = [s for s in specs if not s["target"].endswith("_ratio")]
    if variant in ("partial", "total"):
        cfg["condenser_type"] = {
            "$ref": ENUM + "CondenserType." + variant + "Condenser"
        }
        cfg["condenser_temperature_spec"] = {
            "$ref": ENUM + "TemperatureSpec.customTemperature"
        }
        fix(
            "condenser.control_volume.properties_out[0].temperature",
            356 if variant == "partial" else 352,
        )
    if variant == "side":
        for key in [
            "has_heat_transfer",
            "has_pressure_change",
            "has_liquid_side_draw",
            "has_vapor_side_draw",
        ]:
            cfg[key] = True
        for i in range(1, 11):
            part = (
                f"rectification_section[{i}]"
                if i < 5
                else "feed_tray"
                if i == 5
                else f"stripping_section[{i}]"
            )
            fix(part + ".heat_duty[0]", 100 if i == 4 else 0)
            fix(part + ".deltaP[0]", -300)
            fix(part + ".liq_side_sf", 0.01 if i == 3 else 0)
            fix(part + ".vap_side_sf", 0.01 if i == 7 else 0)
        fix("reboiler.deltaP[0]", 0)
    if variant == "connected":
        for name, kind in [
            ("source", "Feed"),
            ("top", "Product"),
            ("bottom", "Product"),
        ]:
            data["units"][name] = dict(
                type_id="idaes.models.unit_models:" + kind,
                config={"property_package": {"$ref": "thermo"}},
            )
        data["arcs"] = {
            name: dict(source=source, destination=dest)
            for name, source, dest in [
                ("a", "source.outlet", "col.feed"),
                ("b", "col.condenser.distillate", "top.inlet"),
                ("c", "col.reboiler.bottoms", "bottom.inlet"),
            ]
        }
        for spec in specs:
            spec["target"] = spec["target"].replace("col.feed.", "source.outlet.")
    return FlowsheetDocument.model_validate(data)


@pytest.fixture
def inputs():
    return FugInput(
        expected_rev=0,
        expected_state_seq=0,
        light_key="benzene",
        heavy_key="toluene",
        targets=dict(kind="recovery", light_to_distillate=0.85, heavy_to_bottoms=0.89),
        reflux_ratio=1.4,
    )
