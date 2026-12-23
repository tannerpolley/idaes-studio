"""Declarative checks and shared JSON contracts for tray columns."""

from typing import Annotated, Literal
from pydantic import Field, TypeAdapter
from ..contracts.kernel_msgs import Contract, Revision

COLUMN = "distillation:TrayColumn"
NATIVE = "idaes.models_extra.column_models.tray_column:TrayColumn"
ENUM = "idaes.models_extra.column_models.condenser:"
Fraction = Annotated[float, Field(gt=0, lt=1, strict=True)]
Composition = dict[str, float]
NullableComposition = dict[str, float | None]


class ProductSpec(Contract):
    kind: Literal["purity", "recovery"]
    product: Literal["distillate", "bottoms"]
    component: str
    value: Fraction
    replaces: Literal["reflux_ratio", "boilup_ratio"]


class Recovery(Contract):
    kind: Literal["recovery"]
    light_to_distillate: Fraction
    heavy_to_bottoms: Fraction


class Purity(Contract):
    kind: Literal["purity"]
    distillate_light: Fraction
    bottoms_heavy: Fraction


class ColumnInfo(Contract):
    unit_id: str
    components: list[str]
    number_of_trays: int
    feed_tray_location: int
    condenser_type: Literal["totalCondenser", "partialCondenser"]
    temperature_spec: Literal["atBubblePoint", "customTemperature"]
    has_pressure_change: bool
    has_heat_transfer: bool
    has_liquid_side_draw: bool
    has_vapor_side_draw: bool
    fug_available: bool
    fug_unavailable_reason: str | None


class ColumnList(Contract):
    rev: int
    state_seq: int
    columns: list[ColumnInfo]


class Stage(Contract):
    stage_index: int
    idaes_tray_index: int | None
    role: Literal["condenser", "rectification", "feed", "stripping", "reboiler"]
    temperature_K: float
    pressure_Pa: float
    x: NullableComposition
    y: NullableComposition
    k_values: NullableComposition
    liquid_flow_mol_s: float
    vapor_flow_mol_s: float
    heat_duty_W: float | None
    pressure_drop_Pa: float | None


class Product(Contract):
    flow_mol_s: float
    mole_frac: Composition
    recovery: NullableComposition


class Balances(Contract):
    molar_residual_mol_s: float
    mass_residual_kg_s: float
    energy_residual_W: float
    component_residual_mol_s: Composition
    relative_molar: float
    relative_mass: float
    relative_energy: float
    relative_component: NullableComposition
    passed: bool


class ColumnSummary(Contract):
    reflux_ratio: float
    boilup_ratio: float
    condenser_duty_W: float
    reboiler_duty_W: float
    distillate: Product
    bottoms: Product
    vapor_product: Product | None
    balances: Balances


class Profile(Contract):
    rev: int
    state_seq: int
    column: ColumnInfo
    status: Literal["unsolved", "converged", "failed", "unverified"]
    stages: list[Stage]
    summary: ColumnSummary | None
    warnings: list[str]


class FugInput(Contract):
    expected_rev: Revision
    expected_state_seq: Revision
    light_key: str
    heavy_key: str
    targets: Recovery | Purity
    reflux_ratio: float = Field(gt=0)
    q: float | None = None


class FugEstimate(Contract):
    rev: int
    state_seq: int
    unit_id: str
    light_key: str
    heavy_key: str
    q: float
    q_source: Literal["flash", "specified"]
    equilibrium_temperature_K: float
    equilibrium_pressure_Pa: float
    relative_volatility: Composition
    n_min: float
    theta: float
    r_min: float
    reflux_ratio: float
    n_equilibrium: float
    recommended_trays: int
    recommended_feed_tray: int
    distillate: Product
    bottoms: Product
    warnings: list[str]


class WarmStartResult(Contract):
    initialization_job_id: str
    solve_job_id: str | None
    status: Literal["converged", "failed", "infeasible", "cancelled", "timeout"]
    estimate: FugEstimate
    profile: Profile | None
    message: str | None


def enum_name(config, key, enum, allowed, default=None):
    ref = config.get(key, default)
    for name in allowed:
        if ref == {"$ref": ENUM + enum + "." + name}:
            return name
    raise ValueError(f"Invalid {key}")


def condenser_pair(config):
    kind = enum_name(
        config,
        "condenser_type",
        "CondenserType",
        ("totalCondenser", "partialCondenser"),
        {"$ref": ENUM + "CondenserType.totalCondenser"},
    )
    temp = enum_name(
        config,
        "condenser_temperature_spec",
        "TemperatureSpec",
        ("atBubblePoint", "customTemperature"),
    )
    if kind == "partialCondenser" and temp != "customTemperature":
        raise ValueError("Partial condensation requires customTemperature")
    return kind, temp


def feed_sources(doc, name):
    return [
        a.source.removeprefix("fs.")
        for a in doc.arcs.values()
        if a.destination.removeprefix("fs.")
        in (name + ".feed", name + ".feed_tray.feed")
    ]


def validate_columns(doc):
    for name, unit in doc.units.items():
        if unit.type_id != COLUMN:
            continue
        config = unit.config
        n, f = config.get("number_of_trays"), config.get("feed_tray_location")
        if type(n) is not int or n < 3 or type(f) is not int or not 2 <= f < n:
            raise ValueError("Expected at least three trays and an interior feed tray")
        if config.get("dynamic") or config.get("has_holdup"):
            raise ValueError("Tray columns require steady state")
        _, temp = condenser_pair(config)
        ref = config.get("property_package")
        if (
            not isinstance(ref, dict)
            or not isinstance(ref.get("$ref"), str)
            or ref["$ref"] not in doc.property_packages
        ):
            raise ValueError("Expected a declared property package")
        bank = doc.property_packages[ref["$ref"]].config.get("$databank")
        if isinstance(bank, dict) and bank.get("method") == "epc_saft":
            raise ValueError("Tray columns do not support ePC-SAFT packages yet.")
        if bank is not None and (
            not isinstance(bank, dict)
            or bank.get("phases", "VL") != "VL"
            or bank.get("state", "FTPx") not in (None, "FTPx")
        ):
            raise ValueError("Columns require two-phase FTPx")
        feeds = feed_sources(doc, name)
        if len(feeds) > 1:
            raise ValueError("Only one feed is supported")
        fixed = {}
        for s in doc.specs:
            target = s.target.removeprefix("fs.").replace("[0.0", "[0")
            if s.op == "set_spec" and s.fixed:
                fixed[target] = s.value
            elif s.op in ("set_spec", "unfix_spec"):
                fixed.pop(target, None)
        if (
            temp == "customTemperature"
            and name + ".condenser.control_volume.properties_out[0].temperature"
            not in fixed
        ):
            raise ValueError("Fix the custom condenser outlet temperature")
        for path, value in fixed.items():
            if (
                path.startswith(name + ".")
                and path.endswith((".liq_side_sf", ".vap_side_sf"))
                and not 0 <= value < 1
            ):
                raise ValueError("Side draw fractions must be in [0, 1)")
        specs = TypeAdapter(list[ProductSpec]).validate_python(
            config.get("product_specs", [])
        )
        if len({s.replaces for s in specs}) != len(specs):
            raise ValueError("Product specs must replace distinct ratios")
        for s in specs:
            if bank and s.component not in bank.get("components", []):
                raise ValueError(f"Unknown product component in {name}")
            part = "condenser" if s.replaces == "reflux_ratio" else "reboiler"
            if f"{name}.{part}.{s.replaces}" in fixed:
                raise ValueError(f"Cannot replace fixed {s.replaces}")
            for feed in feeds + [
                name + ".feed",
                name + ".feed_tray.feed",
                *(x.removesuffix(".outlet") for x in feeds),
            ]:
                if (
                    s.kind == "recovery"
                    and fixed.get(f"{feed}.mole_frac_comp[0,{s.component}]") == 0
                ):
                    raise ValueError("Recovery requires nonzero feed component")
