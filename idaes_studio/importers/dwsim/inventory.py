"""Reconcile both halves of each graphical connection before mapping process ports."""

from collections import defaultdict
from math import isfinite
from xml.etree.ElementTree import tostring

from idaes_studio.parity.contracts import Stream, Unit, UnsupportedItem
from .reader import field, series


class Inventory:
    def __init__(self, root, report):
        self.report = report
        self.nodes = {}
        self.graphics = {}
        self.tags = {}
        self.records = {}
        self.kind = {}
        self.inputs = defaultdict(dict)
        self.outputs = defaultdict(dict)
        self.energy = defaultdict(list)
        for g in root.findall("GraphicObjects/GraphicObject"):
            key = self.read_field(g, "Name")
            self.tags[key] = self.read_field(g, "Tag", key)
            if not key or key in self.graphics:
                self.issue(
                    key,
                    "GraphicObjects/GraphicObject/Name",
                    key,
                    "Missing or duplicate graphic ID",
                )
            self.graphics[key] = g
        for i, o in enumerate(root.findall("SimulationObjects/SimulationObject")):
            key = self.read_field(o, "Name")
            typ = self.read_field(o, "Type", key)
            item = Unit(
                source_id=key or f"missing_{i}",
                tag=self.tag(key),
                type_id=typ or "unknown",
            )
            report.units.append(item)
            if not key or key in self.nodes:
                self.issue(key, "Name", key, "Missing or duplicate object ID")
                continue
            self.nodes[key] = o
            self.records[key] = item
            kind = typ.split(".")[-1]
            namespace = {
                "MaterialStream": "Thermodynamics.Streams",
                "EnergyStream": "UnitOperations.Streams",
                "Recycle": "UnitOperations.SpecialOps",
            }.get(kind, "UnitOperations.UnitOperations")
            self.kind[key] = kind if typ in (kind, f"DWSIM.{namespace}.{kind}") else typ
            if key not in self.graphics:
                self.issue(key, "GraphicObjects", key, "Missing graphic")
            for flag in (
                "IsAdjustAttached",
                "IsSpecAttached",
                "DynamicsOnly",
                "OverrideCalculationRoutine",
                "OverrideSingleCompoundFlashBehavior",
            ):
                raw = self.read_field(o, flag, key, "false")
                if raw.lower() != "false":
                    self.issue(
                        key,
                        flag,
                        raw,
                        "Active control, dynamic mode or calculation override",
                    )
            phase = self.read_field(o, "ForcePhase", key, "GlobalDef")
            if phase != "GlobalDef":
                self.issue(key, "ForcePhase", phase, "Forced phase")
            for child in o:
                if child.tag in (
                    "Script",
                    "ScriptText",
                    "ScriptCode",
                    "CalculationRoutine",
                ) and (len(child) or (child.text or "").strip()):
                    self.issue(
                        key,
                        child.tag,
                        tostring(child, encoding="unicode"),
                        "Embedded script",
                    )
        forced = self.read_field(root, "Settings/ForceStreamPhase", default="None")
        if forced != "None":
            self.issue("", "Settings/ForceStreamPhase", forced, "Forced stream phase")
        for path in ("Settings/DynamicModeEnabled", "DynamicModeEnabled"):
            raw = self.read_field(root, path, default="false")
            if raw.lower() != "false":
                self.issue("", path, raw, "Dynamic simulation")
        for path in ("ScriptItems", "Scripts", "Reactions"):
            for container in root.findall(path):
                for item in container:
                    self.issue(
                        field(item, "ID"),
                        path + "/" + item.tag,
                        tostring(item, encoding="unicode"),
                        "Scripts and reactions are unsupported",
                    )
                if (container.text or "").strip():
                    self.issue("", path, container.text, "Unsupported content")
        self._connections()

    def read_field(self, node, path, key="", default=""):
        try:
            return field(node, path, default)
        except ValueError as exc:
            self.issue(key, path, [x.text for x in node.findall(path)], str(exc))
            return default

    def tag(self, key):
        return self.tags.get(key, "")

    def issue(self, key, path, raw, reason, severity="error"):
        self.report.unsupported.append(
            UnsupportedItem(
                source_id=key,
                tag=self.tag(key),
                location=path,
                raw_value=raw,
                reason=reason,
                severity=severity,
            )
        )

    def _connections(self):
        edges = defaultdict(dict)
        energy_edges = set()
        for key, g in self.graphics.items():
            kind = self.read_field(g, "ObjectType", key)
            if key not in self.nodes:
                self.report.graphics.append(
                    dict(source_id=key, tag=self.tag(key), type=kind)
                )
                if not kind.startswith("GO_"):
                    self.issue(
                        key,
                        "GraphicObjects/ObjectType",
                        kind,
                        "Graphic without simulation object",
                    )
            elif (
                active := self.read_field(g, "Active", key, "true")
            ).lower() != "true":
                self.issue(
                    key, "GraphicObjects/Active", active, "Inactive process object"
                )
            for group in ("InputConnectors", "OutputConnectors", "EnergyConnector"):
                try:
                    connectors = series(g, group, "Connector")
                except ValueError as exc:
                    self.issue(
                        key,
                        group,
                        [c.attrib for c in g.findall(group + "/Connector")],
                        str(exc),
                    )
                    continue
                for i, c in enumerate(connectors):
                    a = c.attrib
                    path = f"GraphicObjects/{group}/Connector[{i}]"
                    if a.get("IsAttached", "").lower() == "false":
                        if a.get("AttachedToObjID") or a.get("AttachedFromObjID"):
                            self.issue(
                                key,
                                path,
                                a,
                                "Detached connector has an attached object",
                            )
                        continue
                    inbound = group == "InputConnectors" or (
                        group == "EnergyConnector" and "AttachedFromObjID" in a
                    )
                    prefix = "AttachedFrom" if inbound else "AttachedTo"
                    if a.get("ConnType") not in (
                        None,
                        "ConEn",
                        "ConIn" if inbound else "ConOut",
                    ) or a.get("AttachedToObjID" if inbound else "AttachedFromObjID"):
                        self.issue(key, path, a, "Inconsistent connector direction")
                    try:
                        other = a[prefix + "ObjID"]
                        j = int(a[prefix + "ConnIndex"])
                        if j < 0 or a["IsAttached"].lower() != "true":
                            raise ValueError
                    except (KeyError, ValueError):
                        self.issue(key, path, a, "Invalid attachment")
                        continue
                    edge = (other, j, key, i) if inbound else (key, i, other, j)
                    if (
                        group == "EnergyConnector"
                        or a.get("ConnType") == "ConEn"
                        or any(
                            v.lower() == "true"
                            for k, v in a.items()
                            if k.endswith("EnergyConn")
                        )
                    ):
                        energy_edges.add(edge)
                    if inbound in edges[edge]:
                        self.issue(key, path, a, "Duplicate connection")
                    edges[edge][inbound] = a
        for (src, i, dst, j), ends in edges.items():
            power = "EnergyStream" in (self.kind.get(src), self.kind.get(dst))
            row = dict(
                source=src,
                source_port=i,
                destination=dst,
                destination_port=j,
                energy=power,
                output=ends.get(False),
                input=ends.get(True),
            )
            self.report.connections.append(row)
            if len(ends) != 2 or src not in self.nodes or dst not in self.nodes:
                self.issue(
                    src if False in ends else dst,
                    "GraphicObjects/Connectors",
                    row,
                    "Unmatched connection or port index",
                )
                continue
            if power:
                unit, stream = (
                    (dst, src) if self.kind[src] == "EnergyStream" else (src, dst)
                )
                self.energy[unit].append(stream)
                if (
                    self.kind[unit] not in ("Heater", "Cooler")
                    or (src, i, dst, j) not in energy_edges
                    or (i if stream == src else j) != 0
                ):
                    self.issue(
                        unit, "EnergyConnector", row, "Unsupported energy connection"
                    )
                continue
            if (src, i, dst, j) in energy_edges:
                self.issue(
                    src, "EnergyConnector", row, "Energy flag on material connection"
                )
            if (self.kind[src] == "MaterialStream") == (
                self.kind[dst] == "MaterialStream"
            ):
                self.issue(
                    src,
                    "GraphicObjects/Connectors",
                    row,
                    "Expected one material stream endpoint",
                )
            self.inputs[dst][j] = (src, i)
            self.outputs[src][i] = (dst, j)


def stream(inv, key, components, basis):
    node = inv.nodes[key]
    phases = {}
    for phase in node.findall("Phases/Phase"):
        pid = field(phase, "ID")
        if pid in phases:
            raise ValueError(f"Duplicate phase {pid}")
        phases[pid] = phase
    mix = phases["0"]

    def observation(p, name):
        raw = field(phases[p], "Properties/" + name) if p in phases else ""
        return float(raw) if raw else None

    z = {}
    for c in series(mix, "Compounds", "Compound"):
        name = field(c, "Name")
        if name not in components:
            raise ValueError(f"Unresolved stream compound {name}")
        cas = components[name].cas
        if cas in z:
            raise ValueError(f"Duplicate composition {name}")
        raw = field(c, "MoleFraction")
        z[cas] = float(raw) if raw else None
    origins = {}
    vf = observation("2", "molarfraction")
    liquid = observation("1", "molarfraction")
    solid = observation("7", "molarfraction")
    for pid, fraction in (("1", liquid), ("2", vf)):
        if fraction is not None and isfinite(fraction) and not 0 <= fraction <= 1:
            inv.issue(
                key,
                f"Phases/Phase[{pid}]/Properties/molarfraction",
                fraction,
                "Invalid phase fraction",
            )
    if solid not in (None, 0):
        inv.issue(key, "Phases/Phase[7]", str(solid), "Solid phase")
    if vf is None and liquid == 1 and solid in (None, 0):
        vf = 0.0
        origins["vapor_fraction"] = "derived: OverallLiquid = 1"
    elif (
        vf is not None
        and liquid is not None
        and isfinite(vf + liquid)
        and abs(vf + liquid - 1) > 1e-9
    ):
        inv.issue(
            key, "Phases", str((vf, liquid)), "Inconsistent vapor/liquid fractions"
        )
    mass = observation("0", "massflow")
    h = observation("0", "enthalpy")
    role = (
        "feed"
        if not inv.inputs[key]
        else "product"
        if not inv.outputs[key]
        else "internal"
    )
    row = Stream(
        source_id=key,
        tag=inv.tag(key),
        basis=basis,
        role=role,
        z=z,
        temperature_K=observation("0", "temperature"),
        pressure_Pa=observation("0", "pressure"),
        flow_mol_s=observation("0", "molarflow"),
        flow_kg_s=mass,
        vapor_fraction=vf,
        enthalpy_flow_W=None if None in (mass, h) else mass * h * 1000,
        origins=origins,
        calculated={"true": True, "false": False}.get(
            field(node, "Calculated").lower()
        ),
    )
    for k in (
        "temperature_K",
        "pressure_Pa",
        "flow_kg_s",
        "flow_mol_s",
        "vapor_fraction",
        "enthalpy_flow_W",
    ):
        v = getattr(row, k)
        if not isinstance(v, float):
            row.origins[k] = "missing" if v is None else "nonfinite"
    for c in components.values():
        v = row.z.get(c.cas)
        if not isinstance(v, float):
            row.origins["z:" + c.cas] = "missing" if v is None else "nonfinite"
    if row.calculated is not True:
        inv.issue(
            key,
            "Calculated",
            field(node, "Calculated"),
            "Unconfirmed saved result",
            "warning",
        )
    return row
