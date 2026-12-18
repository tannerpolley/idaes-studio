"""Synthetic DWSIM XML, no installation or simulator required."""

from hashlib import sha256
from io import BytesIO
import json
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from click.testing import CliRunner
import pytest

from idaes_studio.cli import main
from idaes_studio.importers.dwsim import import_dwsim
from idaes_studio.importers.dwsim.reader import read_xml
from idaes_studio.importers.dwsim.validate import _compare, _live
from idaes_studio.parity.contracts import Duty, ImportReport, LiveReference
from idaes_studio.workspace import load_flowsheet

pytestmark = pytest.mark.component


def base():
    return ET.fromstring("""<DWSIM_Simulation_Data>
    <PropertyPackages><PropertyPackage><ID>pp</ID><Type>RaoultPropertyPackage</Type></PropertyPackage></PropertyPackages>
    <Compounds><Compound><Name>Benz</Name><CAS_Number>71-43-2</CAS_Number></Compound>
    <Compound><Name>Toluene</Name></Compound></Compounds>
    <SimulationObjects/><GraphicObjects/></DWSIM_Simulation_Data>""")


def add(root, key, kind, body=""):
    if kind == "MaterialStream":
        body = """<DefinedFlow>Mole</DefinedFlow><SpecType>Temperature_and_Pressure</SpecType>
          <Calculated>true</Calculated><Phases><Phase><ID>0</ID><Properties/>
          <Properties><temperature>300</temperature><pressure>101325</pressure><molarflow>40</molarflow>
          <massflow>5</massflow><enthalpy>10</enthalpy></Properties>
          <Compounds><Compound><Name>Benz</Name><MoleFraction>0.4</MoleFraction></Compound>
          <Compound><Name>Toluene</Name><MoleFraction>0.6</MoleFraction></Compound></Compounds><Compounds/>
          </Phase><Phase><ID>1</ID><Properties><molarfraction>1</molarfraction></Properties></Phase>
          <Phase><ID>2</ID><Properties/></Phase></Phases>"""
    obj = ET.fromstring(f"""<SimulationObject><Name>{key}</Name><Type>{kind}</Type>
        <PropertyPackage>pp</PropertyPackage>{body}</SimulationObject>""")
    root.find("SimulationObjects").append(obj)
    graphic = ET.fromstring(f"""<GraphicObject><Name>{key}</Name><Tag>Σ same</Tag>
        <InputConnectors/><OutputConnectors/></GraphicObject>""")
    root.find("GraphicObjects").append(graphic)
    return obj, graphic


def connect(a, b, i=0, j=0):
    for g, k, pos, other, n, side in (
        (a, "OutputConnectors", i, b, j, "To"),
        (b, "InputConnectors", j, a, i, "From"),
    ):
        group = g.find(k)
        while len(group) <= pos:
            ET.SubElement(group, "Connector", IsAttached="false")
        group[pos].attrib = {
            "IsAttached": "true",
            f"Attached{side}ObjID": other.findtext("Name"),
            f"Attached{side}ConnIndex": str(n),
        }


@pytest.fixture
def raw():
    root = base()
    _, a = add(root, "in", "MaterialStream")
    _, h = add(
        root,
        "heat",
        "Cooler",
        """<CalcMode>OutletTemperature</CalcMode><OutletTemperature>290</OutletTemperature>
        <Efficiency>100</Efficiency><DeltaP>200</DeltaP><DeltaQ>3</DeltaQ>""",
    )
    _, b = add(root, "out", "MaterialStream")
    connect(a, h)
    connect(h, b)
    return root


def write(tmp_path, raw):
    p = tmp_path / "case.dwxml"
    p.write_bytes(ET.tostring(raw))
    return p


def test_synthetic_conversion_and_live_evidence(tmp_path, raw):
    source = write(tmp_path, raw)
    project = tmp_path / "new"
    result = CliRunner().invoke(
        main, ["import-dwsim", str(source), "--project", str(project)]
    )
    assert result.exit_code == 0, result.output
    report = ImportReport.model_validate_json(
        (project / "import-report.json").read_bytes()
    )
    assert report.source_sha256 == sha256(source.read_bytes()).hexdigest()
    assert len(report.units) == 3 and len(report.connections) == 2
    assert report.streams[0].origins["vapor_fraction"].startswith("derived")
    assert report.streams[0].enthalpy_flow_W == 50000
    doc = load_flowsheet(project)
    assert len(doc.units) == 3 and len(doc.arcs) == 2
    assert doc.property_packages["thermo"].config["$databank"]["components"] == [
        "benzene",
        "toluene",
    ]
    assert [s.value for s in doc.specs] == [40, 300, 101325, 0.4, 0.6, -200, 290]
    assert report.duties[0].value_W == -3000
    live = LiveReference(
        source_sha256=report.source_sha256,
        engine_version="test",
        streams=report.streams[::-1],
        duties=report.duties,
    )
    path = tmp_path / "live.json"
    for row in live.streams:
        row.basis = "RaoultPropertyPackage"
    path.write_text(live.model_dump_json())
    report = ImportReport.model_validate_json(
        (project / "import-report.json").read_bytes()
    )
    _compare(
        report,
        report.streams,
        [Duty(source_id="heat", kind="heat", value_W=3000)],
        _live(path, report),
    )
    assert (
        report.comparisons[0].feeds["in"].fields["temperature_K"].verdict
        == "within_target"
    )
    assert report.comparisons[0].duties["heat"].signed_delta == 6000
    assert report.comparisons[0].duties["heat"].verdict == "target_miss"
    live.streams.pop()
    path.write_text(live.model_dump_json())
    with pytest.raises(ValueError, match="IDs"):
        _live(path, report)
    live.source_sha256 = "0" * 64
    path.write_text(live.model_dump_json())
    with pytest.raises(ValueError, match="SHA"):
        _live(path, report)


def test_missing_vf_is_not_assumed_zero(tmp_path, raw):
    raw.find(".//molarfraction").text = "0.5"
    r = import_dwsim(write(tmp_path, raw), tmp_path / "project")
    assert r.streams[0].vapor_fraction is None
    assert r.streams[0].origins["vapor_fraction"] == "missing"


@pytest.mark.parametrize(
    "failure",
    [
        "conflict",
        "swapped",
        "script",
        "package",
        "cas",
        "control",
        "dynamic",
        "override",
        "efficiency",
        "spec",
        "unknown",
        "energy",
        "custom",
        "nan",
    ],
)
def test_rejections_inventory_every_object(tmp_path, raw, failure):
    if failure == "conflict":
        ET.SubElement(raw.find(".//Properties"), "temperature").text = "301"
    elif failure == "swapped":
        raw.find(".//OutputConnectors/Connector").set("AttachedToConnIndex", "1")
    elif failure == "script":
        ET.SubElement(
            ET.SubElement(raw, "ScriptItems"), "Script"
        ).text = "raise SystemExit"
    elif failure == "package":
        raw.find("SimulationObjects/SimulationObject/PropertyPackage").text = "other"
    elif failure == "cas":
        ET.SubElement(raw.find("Compounds")[1], "CAS_Number").text = "bad"
    elif failure == "control":
        ET.SubElement(
            raw.find("SimulationObjects")[0], "IsAdjustAttached"
        ).text = "true"
    elif failure == "dynamic":
        ET.SubElement(
            ET.SubElement(raw, "Settings"), "DynamicModeEnabled"
        ).text = "true"
    elif failure == "override":
        ET.SubElement(
            raw.find("PropertyPackages")[0], "PropertyOverrides"
        ).text = '{"custom":1}'
    elif failure == "efficiency":
        raw.find(".//Efficiency").text = "90"
    elif failure == "energy":
        raw.find(".//OutputConnectors/Connector").set("AttachedToEnergyConn", "true")
    elif failure == "custom":
        raw.find("SimulationObjects")[1].find("Type").text = "Custom.Cooler"
    elif failure == "nan":
        raw.find(".//molarflow").text = "NaN"
    elif failure == "spec":
        raw.find(".//SpecType").text = "Pressure_and_Enthalpy"
    else:
        raw.find("SimulationObjects")[1].find("Type").text = "Reactor"
    project = tmp_path / "new"
    report = import_dwsim(write(tmp_path, raw), project)
    assert report.status == "rejected" and report.unsupported
    assert len(report.units) == 3 and len(report.connections) >= 2
    assert (project / "import-report.json").exists() and not (
        project / "flowsheet.yaml"
    ).exists()


def test_reader_limits_and_ambiguity(raw, monkeypatch):
    data = ET.tostring(raw)
    buf = BytesIO()
    with ZipFile(buf, "w") as z:
        z.writestr("id.xml", data)
        z.writestr("preview.png", b"preview")
    assert read_xml(buf.getvalue(), ".dwxmz").tag == raw.tag
    with ZipFile(buf, "a") as z:
        z.writestr("other.dwxml", data)
    with pytest.raises(ValueError, match="exactly one"):
        read_xml(buf.getvalue(), ".dwxmz")
    monkeypatch.setattr("idaes_studio.importers.dwsim.reader.LIMIT", 64)
    with pytest.raises(ValueError, match="Oversized"):
        read_xml(data, ".dwxml")


@pytest.mark.parametrize(
    "suffix,data",
    [
        (".dwxmz", b"bad"),
        (".dwxml", b"<Wrong/>"),
        (
            ".dwxml",
            '<!DOCTYPE x [<!ENTITY x "bad">]><DWSIM_Simulation_Data>&x;</DWSIM_Simulation_Data>'.encode(
                "utf-16"
            ),
        ),
    ],
)
def test_cli_failure_and_unsafe_project(tmp_path, suffix, data):
    source = tmp_path / ("case" + suffix)
    source.write_bytes(data)
    p = tmp_path / "p"
    args = ["import-dwsim", str(source), "--project", str(p)]
    runner = CliRunner()
    assert runner.invoke(main, args).exit_code == 1
    report = p / "import-report.json"
    original = report.read_bytes()
    assert json.loads(original)["status"] == "rejected"
    (p / "hooks.py").write_text("raise SystemExit")
    failure = runner.invoke(main, args)
    assert failure.exit_code == 1
    assert "empty" in json.loads(failure.stdout)["diagnostics"][0]
    assert report.read_bytes() == original


def test_failed_validation_keeps_project(tmp_path, raw, monkeypatch):
    def fail(*args):
        raise ValueError("verification error")

    monkeypatch.setattr("idaes_studio.importers.dwsim.validate.validate", fail)
    p = tmp_path / "new"
    result = CliRunner().invoke(
        main,
        ["import-dwsim", str(write(tmp_path, raw)), "--project", str(p), "--validate"],
    )
    assert result.exit_code == 1 and "verification error" in result.output
    assert (p / "flowsheet.yaml").exists()
    assert (
        json.loads((p / "import-report.json").read_text())["status"]
        == "validation_failed"
    )


def test_encrypted_and_expanding_archive(raw, monkeypatch):
    from zipfile import ZIP_DEFLATED

    buf = BytesIO()
    with ZipFile(buf, "w", compression=ZIP_DEFLATED) as z:
        z.writestr("simulation.dwxml", ET.tostring(raw))
    data = buf.getvalue()
    encrypted = bytearray(data)
    encrypted[6] |= 1
    encrypted[data.index(b"PK\x01\x02") + 8] |= 1
    with pytest.raises(ValueError, match="Encrypted"):
        read_xml(encrypted, ".dwxmz")
    monkeypatch.setattr("idaes_studio.importers.dwsim.reader.LIMIT", len(data))
    with pytest.raises(ValueError, match="Oversized ZIP"):
        read_xml(data, ".dwxmz")


def test_energy_stream_is_counted_once(tmp_path, raw):
    _, energy = add(raw, "energy", "EnergyStream", "<EnergyFlow>3</EnergyFlow>")
    heater = raw.find("GraphicObjects")[1]
    connect(energy, heater, j=1)
    heater.find("InputConnectors")[1].set("ConnType", "ConEn")
    r = import_dwsim(write(tmp_path, raw), tmp_path / "new")
    assert r.status == "imported"
    assert [d.value_W for d in r.duties] == [-3000]
    assert sum(c["energy"] for c in r.connections) == 1
    raw.find(".//EnergyFlow").text = "-3"
    rejected = import_dwsim(write(tmp_path, raw), tmp_path / "wrong")
    assert any(issue.location == "EnergyFlow" for issue in rejected.unsupported)
    assert not (tmp_path / "wrong/flowsheet.yaml").exists()


def test_pr_interactions_require_unique_explicit_pairs(tmp_path, raw):
    pp = raw.find("PropertyPackages/PropertyPackage")
    pp.find("Type").text = "PengRobinsonPropertyPackage"
    missing = import_dwsim(write(tmp_path, raw), tmp_path / "missing")
    assert any("Missing explicit" in i.reason for i in missing.unsupported)
    pairs = ET.SubElement(pp, "InteractionParameters")
    ET.SubElement(
        pairs,
        "InteractionParameter",
        Compound1="Toluene",
        Compound2="Benz",
        Value="-0.004",
    )
    result = import_dwsim(write(tmp_path, raw), tmp_path / "ok")
    assert result.status == "imported"
    doc = load_flowsheet(tmp_path / "ok")
    bank = doc.property_packages["thermo"].config["$databank"]
    assert bank["method"] == "peng_robinson"
    assert bank["bips"] == [{"pair": ["benzene", "toluene"], "kij": -0.004}]
    ET.SubElement(
        pairs, "InteractionParameter", Compound1="Benz", Compound2="Toluene", Value="0"
    )
    conflict = import_dwsim(write(tmp_path, raw), tmp_path / "conflict")
    assert conflict.status == "rejected"
    assert any("Ambiguous PR" in i.reason for i in conflict.unsupported)


@pytest.mark.parametrize("temperature,opt_in", [(300, False), (400, True)])
def test_reject_unapproved_or_vapor_water(tmp_path, raw, temperature, opt_in):
    raw.find(
        "PropertyPackages/PropertyPackage/Type"
    ).text = "SteamTablesPropertyPackage"
    compounds = raw.find("Compounds")
    compounds.remove(compounds[1])
    compounds.find("Compound/CAS_Number").text = "7732-18-5"
    for mix in raw.findall("SimulationObjects/SimulationObject/Phases/Phase/Compounds"):
        if len(mix):
            mix.remove(mix[1])
            mix.find("Compound/MoleFraction").text = "1"
    raw.find(".//temperature").text = str(temperature)
    report = import_dwsim(
        write(tmp_path, raw), tmp_path / "p", allow_if97_to_iapws95=opt_in
    )
    assert report.status == "rejected"
    assert any(
        ("subcooled at" if opt_in else "--allow-if97") in i.reason
        and i.severity == "error"
        for i in report.unsupported
    )


def test_flash_admission_and_phase_ports(tmp_path):
    root = base()
    _, feed = add(root, "feed", "MaterialStream")
    vessel, g = add(
        root,
        "sep",
        "Vessel",
        "<OverrideT>false</OverrideT><OverrideP>false</OverrideP><DeltaQ>0</DeltaQ>",
    )
    connect(feed, g)
    for i, name in enumerate(("vap", "liq")):
        _, product = add(root, name, "MaterialStream")
        connect(g, product, i)
    r = import_dwsim(write(tmp_path, root), tmp_path / "ok")
    assert r.status == "imported"
    assert [s.mapped_port.split(".")[-1] for s in r.streams[1:]] == [
        "vap_outlet",
        "liq_outlet",
    ]
    doc = load_flowsheet(tmp_path / "ok")
    assert doc.specs[-1].target.endswith(".heat_duty[0]") and doc.specs[-1].value == 0
    vessel.find("OverrideP").text = "true"
    r = import_dwsim(write(tmp_path, root), tmp_path / "bad")
    assert r.status == "rejected" and any(
        i.location == "OverrideP" for i in r.unsupported
    )


@pytest.fixture
def column_xml():
    root = base()
    _, feed = add(root, "feed", "MaterialStream")
    col, g = add(
        root,
        "col",
        "DistillationColumn",
        """<NumberOfStages>12</NumberOfStages>
    <CondenserType>Total_Condenser</CondenserType><Stages/><MaterialStreams/>
    <Specs><Spec ID="C"><SType>Stream_Ratio</SType><SpecValue>1.4</SpecValue></Spec>
    <Spec ID="R"><SType>Stream_Ratio</SType><SpecValue>1.3</SpecValue></Spec></Specs>""",
    )
    connect(feed, g)
    for i in range(1, 13):
        col.find("Stages").append(
            ET.fromstring(
                f"<Stage><ID>s{i}</ID><P>101325</P><Efficiency>1</Efficiency><T>368</T></Stage>"
            )
        )
    for i, (name, role, pos) in enumerate(
        [("feed", "Feed", 6), ("top", "Distillate", 1), ("bt", "BottomsLiquid", 12)]
    ):
        if i:
            _, product = add(root, name, "MaterialStream")
            connect(g, product, i - 1)
        col.find("MaterialStreams").append(
            ET.fromstring(f"""<MaterialStream><StreamID>{name}</StreamID>
            <StreamBehavior>{role}</StreamBehavior><AssociatedStage>s{pos}</AssociatedStage></MaterialStream>""")
        )
    return root, col


def test_tray_positions_and_ratio_specs(tmp_path, column_xml):
    root, col = column_xml
    r = import_dwsim(write(tmp_path, root), tmp_path / "ok")
    assert r.status == "imported"
    doc = load_flowsheet(tmp_path / "ok")
    column = next(
        u for u in doc.units.values() if u.type_id == "distillation:TrayColumn"
    )
    assert (column.config["number_of_trays"], column.config["feed_tray_location"]) == (
        10,
        5,
    )
    assert {
        s.target.split(".")[-1]: s.value
        for s in doc.specs
        if s.target.endswith("_ratio")
    } == {"reflux_ratio": 1.4, "boilup_ratio": 1.3}
    col.find("Stages")[1].find("Efficiency").text = "0.5"
    assert import_dwsim(write(tmp_path, root), tmp_path / "bad").status == "rejected"


def test_column_live_reference_ids(tmp_path, column_xml, monkeypatch):
    root, _ = column_xml
    source = write(tmp_path, root)
    report = import_dwsim(source, tmp_path / "saved")
    assert {d.source_id for d in report.duties} == {"col:C", "col:R"}
    # Isolate the real reference join from the numerical solve and export.
    monkeypatch.setattr(
        "idaes_studio.importers.dwsim.validate.validate",
        lambda project, report, reference: _live(reference, report),
    )
    path = tmp_path / "live.json"
    for name, ids in (
        ("native", ["col:C", "col:R"]),
        ("generic", ["condenser", "reboiler"]),
    ):
        live = LiveReference(
            source_sha256=report.source_sha256,
            engine_version="11",
            streams=report.streams,
            duties=[Duty(source_id=k, kind="heat", value_W=0) for k in ids],
        )
        path.write_text(live.model_dump_json())
        project = tmp_path / name
        result = CliRunner().invoke(
            main,
            [
                "import-dwsim",
                str(source),
                "--project",
                str(project),
                "--reference",
                str(path),
            ],
        )
        saved = json.loads((project / "import-report.json").read_text())
        if name == "native":
            assert result.exit_code == 0 and saved["status"] == "validated"
        else:
            assert (
                result.exit_code == 1
                and "object IDs mismatch" in saved["diagnostics"][-1]
            )


def test_project_paths(tmp_path, raw, monkeypatch):
    source = write(tmp_path, raw)
    parent = tmp_path / "parent"
    parent.mkdir()
    monkeypatch.chdir(parent)
    alias = tmp_path / "alias"
    alias.symlink_to(parent, target_is_directory=True)

    def run(project):
        return CliRunner().invoke(
            main, ["import-dwsim", str(source), "--project", str(project)]
        )

    assert run("../out1").exit_code == 0
    assert (tmp_path / "out1/flowsheet.yaml").is_file()
    assert run(alias / "out2").exit_code == 0
    assert (parent / "out2/flowsheet.yaml").is_file()
    target = tmp_path / "empty"
    link = tmp_path / "link"
    link.symlink_to(target, target_is_directory=True)
    assert run(link).exit_code == 1 and not target.exists()
    target.mkdir()
    assert run(link).exit_code == 1 and not any(target.iterdir())
    for path in (parent / "out2", source):
        result = run(path)
        assert result.exit_code == 1 and "empty, non-symlink" in result.output
