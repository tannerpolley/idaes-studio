"""Offline #7 evidence, screening and wire invariants."""

import json
import pytest
import yaml
from pydantic import ValidationError
from benchmarks.cases import CASES, COLUMN_FIXTURE
from benchmarks.contracts import (
    CASE_IDS,
    ENGINES,
    BenchmarkRun,
    Cell,
    Manifest,
    Request,
    Reply,
    Timing,
)
from idaes_studio.parity.contracts import Duty, ImportReport, Stage, Stream
from idaes_studio.parity.compare import compare_field, compare_streams, external_closure

pytestmark = pytest.mark.unit
META = dict(reference_kind="saved", reference_engine="dwsim", actual_engine="studio")
FEED = CASES["loop"].feeds[0]
A, B = "74-82-8", "74-84-0"


@pytest.mark.parametrize(
    "unit,ref,limit",
    [
        ("K", 300, 0.1),
        ("Pa", 101325, 100),
        ("1", 0.5, 0.001),
        ("mol/s", 40, 0.04),
        ("kg/s", 2, 0.002),
        ("W", -120, 0.12),
    ],
)
def test_screening_boundaries(unit, ref, limit):
    assert compare_field(ref, ref + limit, unit).verdict == "within_target"
    miss = compare_field(ref, ref - limit * 1.1, unit)
    assert miss.verdict == "target_miss"
    assert miss.signed_delta == pytest.approx(-limit * 1.1)
    assert miss.abs_delta == pytest.approx(limit * 1.1)
    assert miss.rel_delta == pytest.approx(limit * 1.1 / abs(ref))


def test_stream_join_and_invalid_evidence():
    product = FEED.model_copy(update=dict(role="product", source_id="out"))
    actual = Stream(
        **{
            **product.model_dump(),
            "z": {B: 0.3, A: 0.7},
            "pressure_Pa": float("inf"),
            "temperature_K": None,
        }
    )
    result = compare_streams(
        [FEED, product], [actual, FEED.model_copy(update={"basis": "ideal"})], **META
    )
    assert result.feeds["feed"].fields["temperature_K"].verdict == "unmatched_basis"
    fields = result.predictions["out"].fields
    assert fields["z:" + A].signed_delta == pytest.approx(-0.1)
    assert fields["z:" + B].reference == 0.2
    assert fields["temperature_K"].verdict == "missing"
    assert fields["pressure_Pa"].verdict == "nonfinite"
    report = ImportReport(
        source_sha256="a" * 64, status="validation_failed", comparisons=[result]
    )
    encoded = report.model_dump_json()
    assert (
        json.loads(encoded)["comparisons"][0]["predictions"]["out"]["actual"][
            "pressure_Pa"
        ]
        == "inf"
    )
    assert ImportReport.model_validate_json(encoded) == report
    with pytest.raises(ValueError, match="Duplicate"):
        compare_streams([FEED, FEED], [], **META)


def test_zero_scales_and_physical_stage():
    zero = FEED.model_copy(update=dict(source_id="out", role="product", flow_mol_s=0.0))
    q = Duty(source_id="cool", kind="heat", value_W=-500)
    w = Duty(source_id="pump", kind="work", value_W=0)
    stage = Stage(position=6, temperature_K=369, x={A: 0.2})
    report = compare_streams(
        [FEED, zero],
        [FEED, zero.model_copy(update={"flow_mol_s": 0.009})],
        reference_duties=[q, w],
        actual_duties=[w.model_copy(update={"value_W": 0.6}), q],
        reference_stages=[stage],
        actual_stages=[stage.model_copy(update={"position": 7})],
        **META,
    )
    flow = report.predictions["out"].fields["flow_mol_s"]
    assert (
        flow.limit == 0.01
        and flow.rel_delta is None
        and flow.verdict == "within_target"
    )
    assert report.duties["pump"].limit == 0.5
    assert report.duties["pump"].verdict == "target_miss"
    assert report.stages[6]["x:" + A].verdict == "missing"
    assert compare_field(0, 0, "W").verdict == "missing_scale"


def test_external_signed_balances_and_strict_gate():
    feed = FEED.model_copy(update=dict(flow_kg_s=2.0, enthalpy_flow_W=100.0))
    out = feed.model_copy(
        update=dict(source_id="out", role="product", enthalpy_flow_W=110.0)
    )
    recycle = feed.model_copy(
        update=dict(source_id="return", role="internal", enthalpy_flow_W=1e9)
    )
    duties = [
        Duty(source_id="heater", kind="heat", value_W=-120),
        Duty(source_id="drive", kind="work", value_W=130),
    ]

    def closure(product):
        return external_closure(
            [feed, recycle, product], duties, studio_column=True, verified=True
        )

    assert closure(out).passed
    bad = closure(
        out.model_copy(
            update=dict(z={A: 0.7, B: 0.3}, flow_kg_s=1.9, enthalpy_flow_W=105.0)
        )
    )
    assert not bad.passed and bad.molar_residual_mol_s == 0
    assert bad.mass_residual_kg_s == pytest.approx(0.1)
    assert bad.relative_mass == pytest.approx(0.05)
    assert bad.component_residual_mol_s == {A: 1, B: -1}
    assert bad.relative_component == {A: 0.125, B: 0.5}
    assert bad.energy_residual_W == 5 and bad.relative_energy == 0.02
    assert not closure(out.model_copy(update={"flow_kg_s": None})).passed
    assert not closure(out.model_copy(update={"flow_kg_s": 2.00000003})).passed


def test_column_echo_matches_fixture():
    data = yaml.safe_load(COLUMN_FIXTURE.read_text())
    values = {s["target"]: s["value"] for s in data["specs"]}
    case = CASES["column"]
    config = data["units"]["col"]["config"]
    assert case.specs["trays"] == config["number_of_trays"]
    assert case.specs["feed_position"] == config["feed_tray_location"] + 1
    assert case.specs["reflux_ratio"] == values["col.condenser.reflux_ratio"]
    assert case.specs["boilup_ratio"] == values["col.reboiler.boilup_ratio"]
    feed = case.feeds[0]
    assert (feed.flow_mol_s, feed.temperature_K, feed.pressure_Pa) == tuple(
        values[f"col.feed.{k}[0]"] for k in ("flow_mol", "temperature", "pressure")
    )
    assert feed.z == {
        cas: values[f"col.feed.mole_frac_comp[0,{name}]"]
        for cas, name in case.components.items()
    }


def test_protocol():
    messages = [
        Request(op="probe"),
        Request(op="solve", force=True),
        Request(op="close"),
        *(Request(op="prepare", case=c) for c in CASES.values()),
        Reply(
            op="probe",
            status="ok",
            engine_version="11",
            optimization=dict(
                capability="unknown", tested=False, evidence="probe only"
            ),
        ),
        Reply(op="prepare", status="ok", basis={"method": "PR"}, spec_echo={"kij": 0}),
        Reply(op="solve", status="solved", streams=[FEED], elapsed_ns=42),
        Reply(op="close", status="ok"),
        Reply(op="solve", status="timed_out", reason="deadline"),
    ]
    for msg in messages:
        assert type(msg).model_validate_json(msg.model_dump_json()) == msg
    for invalid in [
        dict(op="prepare"),
        dict(op="close", version=2),
        dict(op="probe", typo=True),
    ]:
        with pytest.raises(ValidationError):
            Request(**invalid)
    with pytest.raises(ValidationError):
        Reply(op="solve", status="solved")
    with pytest.raises(ValidationError):
        Reply(op="probe", status="unavailable")


def test_matrix_and_timing():
    timing = Timing(cold_ns=500, solve_ns=50, forced_ns=(7, 9, 2))
    assert timing.median_ns == 7 and timing.range_ns == (2, 9)
    with pytest.raises(ValidationError):
        Timing(cold_ns=500, solve_ns=50, forced_ns=(7, 9))
    manifest = Manifest(
        git_revision="cedcc3b",
        input_hashes={"flash": "1" * 64},
        cpu="test",
        threads={},
        interpreters={},
        java=None,
        sdk=None,
        native_dependencies={},
        engine_versions={},
        solver_settings={},
        logs=[],
    )
    cells = [
        Cell(case=c, engine=e, status="unavailable", reason="missing executable")
        for c in CASE_IDS
        for e in ENGINES
    ]
    run = BenchmarkRun(manifest=manifest, cells=cells)
    assert len(run.cells) == 20
    assert BenchmarkRun.model_validate_json(run.model_dump_json()) == run
    with pytest.raises(ValidationError):
        BenchmarkRun(manifest=manifest, cells=cells[:-1] + cells[:1])


def test_live_observations_and_source_identity():
    from idaes_studio.parity.contracts import LiveReference

    stream = {**FEED.model_dump(), "vapor_fraction": "NaN"}
    raw = dict(engine_version="11", streams=[stream], source_sha256="a" * 64)
    live = LiveReference(**raw)
    assert live.streams[0].vapor_fraction == "nan"
    assert LiveReference.model_validate_json(live.model_dump_json()) == live
    with pytest.raises(ValidationError):
        LiveReference(**{**raw, "source_sha256": "wrong"})
    with pytest.raises(ValidationError):
        Stream(**{**stream, "temperature_K": True})
