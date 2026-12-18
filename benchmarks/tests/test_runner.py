"""Protocol tests need only Python. Studio checks run separately from collection."""

import sys
from types import SimpleNamespace

import pytest

from benchmarks import runner
from benchmarks.contracts import BenchmarkRun, CASE_IDS, ENGINES
from benchmarks.report import write_report


SCRIPT = """
import json, sys, time
mode=sys.argv[1]
for i,line in enumerate(sys.stdin):
    request=json.loads(line)
    op=request['op']
    if mode=='hang':
        print('{',end='',flush=True)
        time.sleep(60)
    reply=dict(op=op,status='ok')
    if op=='probe':
        reply.update(engine_version='1.2',optimization=dict(capability='unknown',tested=False,evidence='fake'))
    if op=='prepare':
        case=request['case']
        reply.update(basis=dict(thermo=case['thermo'],kij=case['kij']),spec_echo=case['specs'])
        if mode=='unsupported':
            reply.update(status='unsupported',reason='missing model')
    if op=='solve':
        assert request['force']==(i>2)
        feed=case['feeds'][0]
        product=dict(feed,source_id='vapor',role='product',temperature_K=380 if mode=='studio' else 385)
        reply.update(status='solved',elapsed_ns=[100,999,20,30,10][i-2],recalculated=not (mode=='cached' and i==5),
                     streams=[feed,product],stages=[dict(position=1,temperature_K=product['temperature_K'])])
    print(json.dumps(reply),flush=True)
    if op=='close':
        break
"""


def fake(mode):
    return dict(
        available=mode != "absent",
        command=[sys.executable, "-c", SCRIPT, mode],
        cwd=None,
        env=None,
        reason="missing executable",
    )


@pytest.mark.component
def test_matrix(monkeypatch, tmp_path):
    def adapter(engine):
        mode = dict(studio="studio", dwsim="different", neqsim="unsupported").get(
            engine, "absent"
        )
        return SimpleNamespace(get_worker_spec=lambda config: fake(mode))

    monkeypatch.setattr(runner, "get_adapter", adapter)
    monkeypatch.setattr(runner, "version", lambda *args: "version")
    run = runner.run(tmp_path)
    write_report(run, tmp_path)
    saved = BenchmarkRun.model_validate_json(
        (tmp_path / "benchmark-run.json").read_bytes()
    )
    assert len(saved.cells) == 20
    summary = (tmp_path / "summary.md").read_text()
    for case in CASE_IDS:
        for engine in ENGINES:
            assert summary.count(f"| {case} | {engine} |") == 1
    assert "missing executable" in summary and "missing model" in summary
    assert "0.1 kPa" in summary and "0.001 molar vapor fraction" in summary
    assert "Stage 1" in summary
    cell = next(c for c in saved.cells if c.case == "flash" and c.engine == "dwsim")
    assert cell.timing.solve_ns == 100
    assert cell.timing.forced_ns == (20, 30, 10)
    assert cell.timing.median_ns == 20 and cell.timing.range_ns == (10, 30)
    assert cell.parity.feeds["feed"].fields["temperature_K"].signed_delta == 0
    assert cell.parity.predictions["vapor"].fields["temperature_K"].signed_delta == 5
    assert cell.parity.stages[1]["temperature_K"].verdict == "target_miss"
    assert cell.checks["both_phases"] is False


@pytest.mark.unit
@pytest.mark.parametrize("mode,status", [("cached", "failed"), ("hang", "timed_out")])
def test_bad_worker(tmp_path, mode, status):
    cell = runner.run_cell(
        "flash", "studio", tmp_path, fake(mode), timeout=0.5 if mode == "hang" else 10
    )
    assert cell.status == status and not cell.timing
    if mode == "cached":
        assert "cached" in cell.reason and cell.solve.status == "solved"


@pytest.mark.benchmark
@pytest.mark.parametrize("case", CASE_IDS)
def test_studio(tmp_path, case):
    from benchmarks.adapters.studio import get_worker_spec

    cell = runner.run_cell(case, "studio", tmp_path, get_worker_spec(runner.config()))
    assert cell.status == "solved", cell.reason
    opt = cell.probe.optimization
    assert opt.capability == "native" and opt.tested
    assert cell.timing.median_ns > 0
    assert False not in cell.checks.values(), cell.checks
    streams = {s.source_id: s for s in cell.solve.streams}
    closure = cell.closure
    assert (
        max(
            closure.relative_molar,
            closure.relative_mass,
            closure.relative_energy,
            *closure.relative_component.values(),
        )
        < 1e-8
    )
    if case == "column":
        assert closure.passed and len(cell.solve.stages) == 12
        for key, temp, flow in [
            ("distillate", 355.520, 19.100),
            ("bottoms", 377.317, 20.900),
        ]:
            assert streams[key].temperature_K == pytest.approx(temp, abs=0.001)
            assert streams[key].flow_mol_s == pytest.approx(flow, abs=0.001)
        assert cell.checks["reflux_ratio_actual"] == pytest.approx(1.4)
        assert cell.checks["boilup_ratio_actual"] == pytest.approx(1.3)
        cell.solve.stages.append(cell.solve.stages[0])
        runner.evaluate(cell)
        assert cell.checks["profile_positions"] is False
    elif case == "loop":
        assert streams["product"].flow_mol_s == pytest.approx(10)
        assert streams["recycle"].flow_mol_s == pytest.approx(10 / 3)
        assert streams["compressed"].pressure_Pa == pytest.approx(202650)
        assert streams["cooled"].temperature_K == pytest.approx(310)
    else:
        assert all(streams[k].flow_mol_s > 0 for k in ("vapor", "liquid"))
        if case == "mixer-flash":
            assert streams["mixed"].z["71-43-2"] == pytest.approx(0.5)
            assert streams["heated"].temperature_K == pytest.approx(368)


@pytest.mark.unit
def test_raoult_lever_rule_and_component_order():
    from benchmarks.cases import CASES
    from benchmarks.contracts import Stage
    from benchmarks.verify import equilibrium_checks

    # K = (2, 1/2) gives x = 1/3, y = 2/3, and an equimolar feed splits equally.
    case = CASES["column"]
    a, b = case.components
    stage = Stage(
        position=2, temperature_K=368, x={b: 2 / 3, a: 1 / 3}, y={b: 1 / 3, a: 2 / 3}
    )
    props = dict(K=[2, 0.5], stage_Psat_Pa=[[202650, 50662.5]])
    result = equilibrium_checks(case, props, [stage])
    assert result["feed_vapor_fraction"] == pytest.approx(0.5)
    assert result["stage_residuals"][0]["y_minus_Kx"] == {a: 0, b: 0}
    stage.y = stage.x
    residual = equilibrium_checks(case, props, [stage])["stage_residuals"][0]
    assert residual["y_minus_Kx"][a] == pytest.approx(-1 / 3)
