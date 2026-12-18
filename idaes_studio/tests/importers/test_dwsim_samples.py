"""Read trusted bundled v11 samples as data. Only the Studio solver runs."""

from pathlib import Path

from click.testing import CliRunner
import pytest

from idaes_studio.cli import main
from idaes_studio.parity.contracts import ImportReport
from idaes_studio.workspace import load_flowsheet

SAMPLES = Path.home() / ".local/opt/dwsim-11.0.1/samples"
pytestmark = [
    pytest.mark.benchmark,
    pytest.mark.skipif(not SAMPLES.is_dir(), reason="DWSIM v11 samples unavailable"),
]


def run_sample(tmp_path, title, *flags, exit_code=0):
    source = SAMPLES / f"Tutorial {title}.dwxmz"
    project = tmp_path / "project"
    result = CliRunner().invoke(
        main, ["import-dwsim", str(source), "--project", str(project), *flags]
    )
    assert result.exit_code == exit_code, result.output
    report = ImportReport.model_validate_json(
        (project / "import-report.json").read_bytes()
    )
    if exit_code:
        assert report.status == "rejected" and not (project / "flowsheet.yaml").exists()
    return project, report


@pytest.mark.parametrize(
    "title,count",
    [
        ("01 - Mixer Basics", 3),
        ("02 - Heater and Cooler", 3),
        ("07 - Recycle Loops", 6),
    ],
)
def test_validate_water(tmp_path, title, count):
    project, report = run_sample(
        tmp_path, title, "--validate", "--allow-if97-to-iapws95"
    )
    assert report.status == "validated"
    assert report.mappings["degrees_of_freedom"] == 0
    assert report.mappings["export"]["verified"]
    assert (project / "export_flowsheet.py").is_file()
    assert any(
        i.severity == "warning" and "IF97" in i.reason for i in report.unsupported
    )
    (comparison,) = report.comparisons
    rows = comparison.feeds | comparison.predictions
    assert len(rows) == count
    assert set(rows) == {s.source_id for s in report.streams}
    assert all(r.reference and r.actual and r.actual.mapped_port for r in rows.values())
    streams = {r.actual.tag: r.actual for r in rows.values()}
    assert comparison.actual_closure.relative_mass < 1e-8
    assert comparison.actual_closure.relative_energy < 1e-8
    if title.startswith("01"):
        assert streams["Outlet"].flow_kg_s == pytest.approx(150)
        # Frozen comparison target in K, including the change of water model.
        assert streams["Outlet"].temperature_K == pytest.approx(316.01, abs=0.1)
    elif title.startswith("02"):
        assert streams["Hot-Water"].temperature_K == pytest.approx(353.15)
        assert streams["Cooled-Water"].temperature_K == pytest.approx(298.15)
        duties = sorted(d.actual for d in comparison.duties.values())
        assert duties == pytest.approx([-230062.304, 230062.304], rel=0.001)
    else:
        doc = load_flowsheet(project)
        assert len(doc.arcs) == 5
        assert [s.value for s in doc.specs if ".split_fraction" in s.target] == [0.7]
        assert streams["Fresh-Feed"].flow_kg_s == pytest.approx(1)
        assert streams["Product"].flow_kg_s == pytest.approx(1)
        for tag in ("Recycle", "Recycle-Return"):
            assert streams[tag].flow_kg_s == pytest.approx(3 / 7)
        assert comparison.reference_closure.mass_residual_kg_s == pytest.approx(
            -0.00324
        )
        field = rows[streams["Product"].source_id].fields["flow_kg_s"]
        assert field.verdict == "target_miss" and field.reference == pytest.approx(
            1.00324
        )


def test_nrtl_retains_parameters(tmp_path):
    _, report = run_sample(tmp_path, "03 - Simple Flash Drum", exit_code=1)
    params = next(
        i for i in report.unsupported if "InteractionParameters_NRTL" in i.location
    )
    assert [params.raw_value[k] for k in ("A12", "A21", "alpha12")] == [
        "-57.9601",
        "1241.7396",
        "0.2937",
    ]
    assert len(report.streams) == 4 and len(report.connections) == 5


def test_column_retains_bottoms_spec(tmp_path):
    _, report = run_sample(tmp_path, "10 - Benzene Toluene Separation", exit_code=1)
    column = next(u for u in report.units if u.tag == "DC-1")
    stages = column.specs["Stages"]
    assert (
        len(stages) == 30
        and column.specs["MaterialStreams"][0]["AssociatedStage"] == stages[15]["ID"]
    )
    spec = next(
        i
        for i in report.unsupported
        if i.source_id == column.source_id and i.location == "Specs/Spec"
    )
    assert spec.raw_value == dict(
        ID="R", SType="Product_Molar_Flow_Rate", SpecValue="50", SpecUnit="mol/s"
    )
