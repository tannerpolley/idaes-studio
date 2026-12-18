"""Translate only independent specifications, never saved tear or product results."""

from functools import partial
from math import isclose, isfinite
import re

from idaes_studio.databank import store
from idaes_studio.distillation.contracts import COLUMN, ENUM
from idaes_studio.parity.contracts import Duty
from idaes_studio.workspace.schema import FlowsheetDocument

from .inventory import Inventory, stream
from .reader import field, number, series
from .thermo import LiquidWater, package, resolve

UNITS = "idaes.models.unit_models."
MATERIAL = "MaterialStream"
ENERGY = "EnergyStream"


def convert(root, report, *, allow_if97_to_iapws95=False):
    inv = Inventory(root, report)
    components = {}
    for c in root.findall("Compounds/Compound"):
        name = cas = ""
        try:
            name, cas = field(c, "Name"), field(c, "CAS_Number")
            if not name or name in components:
                raise ValueError("Missing or duplicate compound name")
            components[name] = resolve(name, cas)
        except ValueError as exc:
            inv.issue(name, "Compounds/Compound", cas, str(exc))
    report.mappings["compounds"] = {name: c.id for name, c in components.items()}
    packages = root.findall("PropertyPackages/PropertyPackage")
    if len(packages) != 1 or not inv.read_field(packages[0], "ID"):
        inv.issue(
            "",
            "PropertyPackages",
            [inv.read_field(p, "ID") for p in packages],
            "Expected one identified package",
        )
    result = None
    pid = ""
    for p in packages:
        try:
            pid = field(p, "ID")
            report.mappings["property_package"] = dict(
                id=pid, type=field(p, "Type"), name=field(p, "ComponentName")
            )
            result = package(
                p, components, allow_if97_to_iapws95, partial(inv.issue, pid)
            )
        except ValueError as exc:
            inv.issue(
                pid, "PropertyPackages", [t.text for t in p.findall("Type")], str(exc)
            )
    basis = result.spec.method if result else "unsupported"
    water = (
        LiquidWater()
        if basis == "iapws95" and result.ok and allow_if97_to_iapws95
        else None
    )
    rows = {}
    for key, o in inv.nodes.items():
        ref = inv.read_field(o, "PropertyPackage", key)
        kind = inv.kind[key]
        if ref != pid and (ref or kind not in ("Splitter", "Recycle", ENERGY)):
            inv.issue(key, "PropertyPackage", ref, "Missing or mixed package reference")
        if kind == MATERIAL:
            try:
                row = stream(inv, key, components, basis)
                rows[key] = row
                report.streams.append(row)
                if water:
                    if row.vapor_fraction not in (0, None) or row.z != {"7732-18-5": 1}:
                        raise ValueError("Expected liquid pure water")
                    water.check(row.temperature_K, row.pressure_Pa)
            except (ValueError, KeyError, TypeError) as exc:
                inv.issue(key, "Phases", key, str(exc))
    builder = Builder(inv, rows, components, water, basis)
    for i, (key, o) in enumerate(inv.nodes.items()):
        try:
            builder.add(key, o, i)
        except (ValueError, KeyError, TypeError, IndexError, ZeroDivisionError) as exc:
            inv.issue(
                key,
                "SimulationObjects/SimulationObject",
                inv.records[key].type_id,
                f"Invalid object: {exc}",
            )
    if not any(r.role == "feed" for r in rows.values()) or not any(
        r.role == "product" for r in rows.values()
    ):
        inv.issue("", "SimulationObjects", None, "Expected material feed and product")
    if any(x.severity == "error" for x in report.unsupported):
        return None
    return builder.document(result)


class Builder:
    def __init__(self, inv, rows, components, water, basis):
        self.inv = inv
        self.rows = rows
        self.components = components
        self.water = water
        self.basis = basis
        self.units = {}
        self.specs = []
        self.positions = {}
        self.ports = {}
        self.tears = {}

    def add(self, key, o, index):
        inv = self.inv
        kind = inv.kind[key]
        record = inv.records[key]
        name = f"u{index}_" + re.sub("[^A-Za-z0-9_]", "_", record.tag)[:48]
        ins, outs = inv.inputs[key], inv.outputs[key]
        config = {"property_package": {"$ref": "thermo"}}

        def fix(target, value, units=None):
            if not isfinite(value):
                inv.issue(key, target, str(value), "Expected a finite specification")
                return
            self.specs.append(dict(target=f"{name}.{target}", value=value, units=units))

        def require(path, expected):
            actual = field(o, path)
            if actual != expected:
                inv.issue(key, path, actual, f"Expected {expected}")

        def ports(inputs, outputs):
            if ins.keys() != inputs.keys() or outs.keys() != outputs.keys():
                inv.issue(
                    key,
                    "GraphicObjects/Connectors",
                    dict(inputs=list(ins), outputs=list(outs)),
                    "Unsupported connected ports",
                )
            for direction, mapping in (("in", inputs), ("out", outputs)):
                for i, port in mapping.items():
                    self.ports[key, direction, i] = name + "." + port

        if kind == MATERIAL:
            row = self.rows[key]
            if (set(ins) | set(outs)) != {0}:
                raise ValueError("Expected connected material port 0")
            if row.role == "internal":
                return
            if row.role == "feed":
                kind = "Feed"
                require("SpecType", "Temperature_and_Pressure")
                flow = field(o, "DefinedFlow")
                record.specs = dict(DefinedFlow=flow, SpecType=field(o, "SpecType"))
                if (
                    set(row.z) != {c.cas for c in self.components.values()}
                    or not all(
                        isinstance(z, float) and 0 <= z <= 1 for z in row.z.values()
                    )
                    or not isclose(sum(row.z.values()), 1, rel_tol=1e-12)
                ):
                    raise ValueError("Invalid feed mole fractions")
                mol = row.flow_mol_s
                if flow == "Mass":
                    mw = (
                        self.water.mw
                        if self.water
                        else sum(
                            row.z[c.cas] * store.compound_data(c.id)["mw"]["value"]
                            for c in self.components.values()
                        )
                    )
                    record.specs["mw_kg_mol"] = mw
                    mol = row.flow_kg_s / mw
                elif flow != "Mole":
                    inv.issue(key, "DefinedFlow", flow, "Expected Mass or Mole")
                if not all(
                    isinstance(x, float) and x > 0
                    for x in (mol, row.temperature_K, row.pressure_Pa)
                ):
                    raise ValueError("Invalid independent feed state")
                fix("flow_mol[0]", mol, "mol/s")
                fix("temperature[0]", row.temperature_K, "K")
                fix("pressure[0]", row.pressure_Pa, "Pa")
                if self.basis != "iapws95":
                    for c in self.components.values():
                        fix(f"mole_frac_comp[0,{c.id}]", row.z[c.cas])
            else:
                kind = "Product"
        elif kind == ENERGY:
            record.specs = {"EnergyFlow": field(o, "EnergyFlow")}
            if sum(edges.count(key) for edges in inv.energy.values()) != 1:
                raise ValueError("Energy stream requires one supported unit")
            return
        elif kind == "Mixer":
            require("PressureCalculation", "Minimum")
            if len(ins) < 2:
                raise ValueError("Mixer requires multiple inlets")
            inputs = {i: f"inlet_{i}" for i in sorted(ins)}
            ports(inputs, {0: "outlet"})
            config["inlet_list"] = list(inputs.values())
        elif kind in ("Heater", "Cooler"):
            ports({0: "inlet"}, {0: "outlet"})
            require("CalcMode", "OutletTemperature")
            efficiencies = [
                number(o, k) for k in ("Efficiency", "Eficiencia") if field(o, k)
            ]
            if not efficiencies or set(efficiencies) != {100}:
                inv.issue(
                    key, "Efficiency", efficiencies, "Expected 100 percent efficiency"
                )
            config["has_pressure_change"] = True
            dp = number(o, "DeltaP")
            t = number(o, "OutletTemperature")
            if t <= 0:
                inv.issue(
                    key,
                    "OutletTemperature",
                    t,
                    "Expected positive absolute temperature",
                )
            if self.water:
                self.water.check(t, self.rows[ins[0][0]].pressure_Pa - dp)
            fix("deltaP[0]", -dp, "Pa")
            fix("outlet.temperature[0]", t, "K")
            energy = inv.energy[key]
            if len(energy) > 1:
                raise ValueError("Ambiguous energy streams")
            q = field(o, "DeltaQ")
            origin = "DeltaQ"
            if energy:
                e = field(inv.nodes[energy[0]], "EnergyFlow")
                if e and q and float(e) != float(q):
                    inv.issue(
                        key, "EnergyFlow", [q, e], "Conflicting heat duty observations"
                    )
                if not q:
                    q, origin = e, "EnergyFlow"
            power = float(q) * (-1000 if kind == "Cooler" else 1000) if q else None
            inv.report.duties.append(
                Duty(source_id=key, kind="heat", value_W=power, origin=origin)
            )
            kind = "Heater"
        elif kind == "Splitter":
            require("OperationMode", "SplitRatios")
            outputs = {i: f"outlet_{i}" for i in sorted(outs)}
            ports({0: "inlet"}, outputs)
            ratios = [float(x.text) for x in series(o, "SplitRatios", "SplitRatio")]
            if (
                len(outs) < 2
                or any(
                    not 0 <= v <= 1 or (i not in outs and v != 0)
                    for i, v in enumerate(ratios)
                )
                or not isclose(sum(ratios[i] for i in outs), 1, rel_tol=1e-12)
            ):
                raise ValueError(f"Invalid connected split ratios {ratios}")
            config["outlet_list"] = list(outputs.values())
            for i, port in list(outputs.items())[:-1]:
                fix(f"split_fraction[0,{port}]", ratios[i])
            kind = "Separator"
        elif kind == "Recycle":
            if set(ins) != {0} or set(outs) != {0}:
                raise ValueError("Expected one tear inlet and outlet")
            if any(self.rows[s].role != "internal" for s in (ins[0][0], outs[0][0])):
                raise ValueError("A recycle requires two internal material streams")
            self.tears[ins[0][0]] = outs[0][0]
            record.specs = dict(inlet=ins[0][0], outlet=outs[0][0])
            return
        elif kind == "Vessel":
            ports({0: "inlet"}, {0: "vap_outlet", 1: "liq_outlet"})
            require("OverrideT", "false")
            require("OverrideP", "false")
            for prop, default in (("DeltaQ", ""), ("DeltaP", "0")):
                if number(o, prop, default) != 0:
                    inv.issue(
                        key,
                        prop,
                        field(o, prop),
                        "Expected adiabatic VL vessel without pressure drop",
                    )
            if self.basis == "iapws95":
                inv.issue(
                    key,
                    "PropertyPackage",
                    field(o, "PropertyPackage"),
                    "A flash requires a VL package",
                )
            config.update(has_pressure_change=False, has_heat_transfer=True)
            fix("heat_duty[0]", 0, "W")
            kind = "Flash"
        elif kind == "DistillationColumn":
            ports({0: "feed"}, {0: "condenser.distillate", 1: "reboiler.bottoms"})
            require("CondenserType", "Total_Condenser")
            self.column(key, o, config, fix)
            kind = COLUMN
        else:
            inv.issue(key, "Type", record.type_id, "Unsupported simulation object")
            return
        record.mapped_id = name
        type_id = COLUMN if kind == COLUMN else f"{UNITS}{kind.lower()}:{kind}"
        self.units[name] = dict(type_id=type_id, config=config)
        g = inv.graphics[key]
        self.positions[name] = dict(x=number(g, "X", "0"), y=number(g, "Y", "0"))

    def column(self, key, o, config, fix):
        inv = self.inv
        stages = [
            {k: field(x, k) for k in ("ID", "P", "T", "Efficiency")}
            for x in series(o, "Stages", "Stage")
        ]
        streams = [
            {k: field(x, k) for k in ("StreamID", "StreamBehavior", "AssociatedStage")}
            for x in series(o, "MaterialStreams", "MaterialStream")
        ]
        specs = [
            dict(
                ID=x.get("ID"),
                **{k: field(x, k) for k in ("SType", "SpecValue", "SpecUnit")},
            )
            for x in series(o, "Specs", "Spec")
        ]
        n = int(field(o, "NumberOfStages"))
        inv.records[key].specs = dict(
            NumberOfStages=n,
            CondenserType=field(o, "CondenserType"),
            Stages=stages,
            MaterialStreams=streams,
            Specs=specs,
        )
        if sorted(s["ID"] or "" for s in specs) != ["C", "R"]:
            inv.issue(key, "Specs", specs, "Expected C and R specs")
        for spec in specs:
            if (
                spec["SType"] != "Stream_Ratio"
                or spec["SpecUnit"]
                or not 0 < float(spec["SpecValue"]) < float("inf")
            ):
                inv.issue(
                    key, "Specs/Spec", spec, "Only dimensionless Stream_Ratio supported"
                )
            else:
                fix(
                    "condenser.reflux_ratio"
                    if spec["ID"] == "C"
                    else "reboiler.boilup_ratio",
                    float(spec["SpecValue"]),
                )
        ids = [s["ID"] for s in stages]
        if (
            n < 5
            or not 0 < float(stages[0]["P"]) < float("inf")
            or len(set(ids)) != n
            or len(ids) != n
            or "" in ids
            or any(
                float(s["Efficiency"]) != 1 or float(s["P"]) != float(stages[0]["P"])
                for s in stages
            )
        ):
            raise ValueError("Expected unique isobaric equilibrium stages")
        if (
            self.basis == "iapws95"
            or number(o, "TotalCondenserSubcoolingDeltaT", "0")
            or number(o, "CondenserDeltaP", "0")
            or field(o, "RateBased", "false") != "false"
        ):
            raise ValueError("Expected equilibrium column with bubble-point condenser")
        by_role = {s["StreamBehavior"]: s for s in streams}
        expected = {
            "Feed": inv.inputs[key][0][0],
            "Distillate": inv.outputs[key][0][0],
            "BottomsLiquid": inv.outputs[key][1][0],
        }
        if (
            len(streams) != 3
            or {k: s["StreamID"] for k, s in by_role.items()} != expected
            or by_role["Distillate"]["AssociatedStage"] != ids[0]
            or by_role["BottomsLiquid"]["AssociatedStage"] != ids[-1]
        ):
            raise ValueError("Incompatible column streams or stages")
        feed = ids.index(by_role["Feed"]["AssociatedStage"])
        if not 2 <= feed < n - 2:
            inv.issue(
                key,
                "MaterialStreams/MaterialStream",
                by_role["Feed"],
                "Expected an interior feed tray",
            )
        # DWSIM reports both duties as heat removed, in kW.
        for end, tag in (("C", "CondenserDuty"), ("R", "ReboilerDuty")):
            raw = field(o, tag)
            inv.report.duties.append(
                Duty(
                    source_id=f"{key}:{end}",
                    kind="heat",
                    value_W=-1000 * float(raw) if raw else None,
                    origin=tag,
                )
            )
        config.update(
            number_of_trays=n - 2,
            feed_tray_location=feed,
            condenser_type={"$ref": ENUM + "CondenserType.totalCondenser"},
            condenser_temperature_spec={"$ref": ENUM + "TemperatureSpec.atBubblePoint"},
            has_pressure_change=False,
            has_heat_transfer=False,
            has_liquid_side_draw=False,
            has_vapor_side_draw=False,
            product_specs=[],
        )
        fix("condenser.condenser_pressure[0]", float(stages[0]["P"]), "Pa")

    def document(self, result):
        inv = self.inv
        arcs = {}
        for key, row in self.rows.items():
            if key in self.tears.values():
                continue
            if row.role == "feed":
                source = inv.records[key].mapped_id + ".outlet"
            else:
                unit, i = inv.inputs[key][0]
                source = self.ports[unit, "out", i]
            if row.role == "product":
                dest = inv.records[key].mapped_id + ".inlet"
            else:
                tail = self.tears.get(key, key)
                unit, i = inv.outputs[tail][0]
                dest = self.ports[unit, "in", i]
                if tail != key:
                    try:
                        self.anchor(unit, key)
                    except (KeyError, ValueError) as exc:
                        inv.issue(
                            unit, "Recycle", dict(inlet=key, outlet=tail), str(exc)
                        )
                        return None
                    self.rows[tail].mapped_port = dest
            # Use the physical feed state at the process inlet. A column uses
            # tighter VLE smoothing here than the upstream boundary block.
            row.mapped_port = (
                dest if row.role == "feed" and dest.endswith(".feed") else source
            )
            arcs[f"arc_{len(arcs)}"] = dict(source=source, destination=dest)
        targets = [
            name
            for name, b in self.units.items()
            if not self.water or b["type_id"].endswith(":Feed")
        ]
        return FlowsheetDocument(
            version=1,
            name="DWSIM import",
            mode="simulate",
            property_packages={
                "thermo": dict(
                    type_id=result.type_id,
                    config={"$databank": result.spec.model_dump(mode="json")},
                )
            },
            units=self.units,
            arcs=arcs,
            specs=self.specs,
            canvas=dict(positions=self.positions),
            initialization=dict(strategy="legacy", targets=targets),
            solver=dict(name="ipopt", options={}),
        )

    def anchor(self, mixer, key):
        inv = self.inv
        fresh = [
            self.rows[k]
            for k, _ in inv.inputs[mixer].values()
            if self.rows[k].role == "feed"
        ]
        if (
            inv.kind[mixer] != "Mixer"
            or len(self.tears) != 1
            or len(fresh) != 1
            or len(inv.inputs[mixer]) != 2
        ):
            raise ValueError("Unsupported recycle mixer")
        pressure = fresh[0].pressure_Pa
        if self.rows[self.tears[key]].pressure_Pa != pressure:
            raise ValueError("Expected isobaric tear outlet")
        seen = set()
        while True:
            unit, _ = inv.inputs[key][0]
            if self.rows[key].pressure_Pa != pressure or unit in seen:
                raise ValueError("Expected isobaric return loop")
            if unit == mixer:
                break
            seen.add(unit)
            if (
                inv.kind[unit] not in ("Heater", "Cooler", "Splitter")
                or number(inv.nodes[unit], "DeltaP", "0") != 0
            ):
                raise ValueError("Expected zero-drop recycle")
            key = inv.inputs[unit][0][0]
        name = inv.records[mixer].mapped_id
        self.units[name]["config"]["momentum_mixing_type"] = {
            "$ref": UNITS + "mixer:MomentumMixingType.none"
        }
        self.specs.append(
            dict(target=name + ".outlet.pressure[0]", value=pressure, units="Pa")
        )
        inv.report.diagnostics.append(
            "Isobaric tear collapsed. Mixer outlet anchored once at fresh pressure."
        )
