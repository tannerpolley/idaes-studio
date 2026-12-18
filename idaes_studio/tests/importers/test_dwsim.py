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

pytestmark=pytest.mark.component


def base():
    return ET.fromstring("""<DWSIM_Simulation_Data>
    <PropertyPackages><PropertyPackage><ID>pp</ID><Type>RaoultPropertyPackage</Type></PropertyPackage></PropertyPackages>
    <Compounds><Compound><Name>Benz</Name><CAS_Number>71-43-2</CAS_Number></Compound>
    <Compound><Name>Toluene</Name></Compound></Compounds>
    <SimulationObjects/><GraphicObjects/></DWSIM_Simulation_Data>""")


def add(root,key,kind,body=""):
    if kind=="MaterialStream":
        body="""<DefinedFlow>Mole</DefinedFlow><SpecType>Temperature_and_Pressure</SpecType>
          <Calculated>true</Calculated><Phases><Phase><ID>0</ID><Properties/>
          <Properties><temperature>300</temperature><pressure>101325</pressure><molarflow>40</molarflow>
          <massflow>5</massflow><enthalpy>10</enthalpy></Properties>
          <Compounds><Compound><Name>Benz</Name><MoleFraction>0.4</MoleFraction></Compound>
          <Compound><Name>Toluene</Name><MoleFraction>0.6</MoleFraction></Compound></Compounds><Compounds/>
          </Phase><Phase><ID>1</ID><Properties><molarfraction>1</molarfraction></Properties></Phase>
          <Phase><ID>2</ID><Properties/></Phase></Phases>"""
    obj=ET.fromstring(f"""<SimulationObject><Name>{key}</Name><Type>{kind}</Type>
        <PropertyPackage>pp</PropertyPackage>{body}</SimulationObject>""")
    root.find("SimulationObjects").append(obj)
    graphic=ET.fromstring(f"""<GraphicObject><Name>{key}</Name><Tag>Σ same</Tag>
        <InputConnectors/><OutputConnectors/></GraphicObject>""")
    root.find("GraphicObjects").append(graphic)
    return obj,graphic


def connect(a,b,i=0,j=0):
    for g,k,pos,other,n,side in ((a,"OutputConnectors",i,b,j,"To"),(b,"InputConnectors",j,a,i,"From")):
        group=g.find(k)
        while len(group)<=pos:
            ET.SubElement(group,"Connector",IsAttached="false")
        group[pos].attrib={"IsAttached":"true",f"Attached{side}ObjID":other.findtext("Name"),f"Attached{side}ConnIndex":str(n)}


@pytest.fixture
def raw():
    root=base()
    _,a=add(root,"in","MaterialStream")
    _,h=add(root,"heat","Cooler","""<CalcMode>OutletTemperature</CalcMode><OutletTemperature>290</OutletTemperature>
        <Efficiency>100</Efficiency><DeltaP>200</DeltaP><DeltaQ>3</DeltaQ>""")
    _,b=add(root,"out","MaterialStream")
    connect(a,h)
    connect(h,b)
    return root


def write(tmp_path,raw):
    p=tmp_path/"case.dwxml"
    p.write_bytes(ET.tostring(raw))
    return p


def test_synthetic_conversion_and_live_evidence(tmp_path,raw):
    source=write(tmp_path,raw)
    project=tmp_path/"new"
    result=CliRunner().invoke(main,["import-dwsim",str(source),"--project",str(project)])
    assert result.exit_code==0,result.output
    report=ImportReport.model_validate_json((project/"import-report.json").read_bytes())
    assert report.source_sha256==sha256(source.read_bytes()).hexdigest()
    assert len(report.units)==3 and len(report.connections)==2
    assert report.streams[0].origins["vapor_fraction"].startswith("derived")
    assert report.streams[0].enthalpy_flow_W==50000
    doc=load_flowsheet(project)
    assert len(doc.units)==3 and len(doc.arcs)==2
    assert doc.property_packages["thermo"].config["$databank"]["components"]==["benzene","toluene"]
    assert [s.value for s in doc.specs]==[40,300,101325,.4,.6,-200,290]
    assert report.duties[0].value_W==-3000
    live=LiveReference(source_sha256=report.source_sha256,engine_version="test",streams=report.streams[::-1],duties=report.duties)
    path=tmp_path/"live.json"
    path.write_text(live.model_dump_json())
    _compare(report,report.streams,[Duty(source_id="heat",kind="heat",value_W=3000)],_live(path,report))
    assert report.comparisons[0].duties["heat"].signed_delta==6000
    assert report.comparisons[0].duties["heat"].verdict=="target_miss"
    live.streams.pop()
    path.write_text(live.model_dump_json())
    with pytest.raises(ValueError,match="IDs"):
        _live(path,report)
    live.source_sha256="0"*64
    path.write_text(live.model_dump_json())
    with pytest.raises(ValueError,match="SHA"):
        _live(path,report)


def test_missing_vf_is_not_assumed_zero(tmp_path,raw):
    raw.find(".//molarfraction").text="0.5"
    r=import_dwsim(write(tmp_path,raw),tmp_path/"project")
    assert r.streams[0].vapor_fraction is None
    assert r.streams[0].origins["vapor_fraction"]=="missing"


@pytest.mark.parametrize("failure",["conflict","swapped","script","package","cas","control","dynamic","override","efficiency","spec","unknown"])
def test_rejections_inventory_every_object(tmp_path,raw,failure):
    if failure=="conflict":
        ET.SubElement(raw.find(".//Properties"),"temperature").text="301"
    elif failure=="swapped":
        raw.find(".//OutputConnectors/Connector").set("AttachedToConnIndex","1")
    elif failure=="script":
        ET.SubElement(ET.SubElement(raw,"ScriptItems"),"Script").text="raise SystemExit"
    elif failure=="package":
        raw.find("SimulationObjects/SimulationObject/PropertyPackage").text="other"
    elif failure=="cas":
        ET.SubElement(raw.find("Compounds")[1],"CAS_Number").text="bad"
    elif failure=="control":
        ET.SubElement(raw.find("SimulationObjects")[0],"IsAdjustAttached").text="true"
    elif failure=="dynamic":
        ET.SubElement(ET.SubElement(raw,"Settings"),"DynamicModeEnabled").text="true"
    elif failure=="override":
        ET.SubElement(raw.find("PropertyPackages")[0],"PropertyOverrides").text='{"custom":1}'
    elif failure=="efficiency":
        raw.find(".//Efficiency").text="90"
    elif failure=="spec":
        raw.find(".//SpecType").text="Pressure_and_Enthalpy"
    else:
        raw.find("SimulationObjects")[1].find("Type").text="Reactor"
    project=tmp_path/"new"
    report=import_dwsim(write(tmp_path,raw),project)
    assert report.status=="rejected" and report.unsupported
    assert len(report.units)==3 and len(report.connections)>=2
    assert (project/"import-report.json").exists() and not (project/"flowsheet.yaml").exists()


def test_reader_limits_and_ambiguity(raw,monkeypatch):
    data=ET.tostring(raw)
    buf=BytesIO()
    with ZipFile(buf,"w") as z:
        z.writestr("id.xml",data)
        z.writestr("preview.png",b"preview")
    assert read_xml(buf.getvalue(),".dwxmz").tag==raw.tag
    with ZipFile(buf,"a") as z:
        z.writestr("other.dwxml",data)
    with pytest.raises(ValueError,match="exactly one"):
        read_xml(buf.getvalue(),".dwxmz")
    monkeypatch.setattr("idaes_studio.importers.dwsim.reader.LIMIT",64)
    with pytest.raises(ValueError,match="Oversized"):
        read_xml(data,".dwxml")


@pytest.mark.parametrize("suffix,data",[(".dwxmz",b"bad"),(".dwxml",b"<Wrong/>"),
    (".dwxml",'<!DOCTYPE x [<!ENTITY x "bad">]><DWSIM_Simulation_Data>&x;</DWSIM_Simulation_Data>'.encode("utf-16"))])
def test_cli_failure_and_unsafe_project(tmp_path,suffix,data):
    source=tmp_path/("case"+suffix)
    source.write_bytes(data)
    p=tmp_path/"p"
    args=["import-dwsim",str(source),"--project",str(p)]
    runner=CliRunner()
    assert runner.invoke(main,args).exit_code==1
    report=p/"import-report.json"
    original=report.read_bytes()
    assert json.loads(original)["status"]=="rejected"
    (p/"hooks.py").write_text("raise SystemExit")
    failure=runner.invoke(main,args)
    assert failure.exit_code==1
    assert "empty" in json.loads(failure.stdout)["diagnostics"][0]
    assert report.read_bytes()==original


def test_failed_validation_keeps_project(tmp_path,raw,monkeypatch):
    def fail(*args):
        raise ValueError("verification error")
    monkeypatch.setattr("idaes_studio.importers.dwsim.validate.validate",fail)
    p=tmp_path/"new"
    result=CliRunner().invoke(main,["import-dwsim",str(write(tmp_path,raw)),"--project",str(p),"--validate"])
    assert result.exit_code==1 and "verification error" in result.output
    assert (p/"flowsheet.yaml").exists()
    assert json.loads((p/"import-report.json").read_text())["status"]=="validation_failed"
