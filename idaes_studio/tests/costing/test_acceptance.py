import json
from pathlib import Path
import subprocess
import sys

import pytest

from idaes_studio.costing.contracts import Sweep
from idaes_studio.costing import worker
from idaes_studio.workspace import load_flowsheet, generate_python, export_python


@pytest.mark.solver
@pytest.mark.integration
def test_benchmark(hda, monkeypatch, tmp_path):
    doc = load_flowsheet(hda)
    (hda / "process.py").write_text(
        generate_python(doc.model_copy(update={"costing": None}))
    )

    def run(*args):
        with (hda / "test.log").open("a") as log:
            result = subprocess.run(
                args, cwd=hda, stdout=log, stderr=subprocess.STDOUT, timeout=600
            )
        assert result.returncode == 0, (hda / "test.log").read_text()[-2500:]

    run(sys.executable, str(Path(__file__).with_name("reference.py")))
    ref = json.loads((hda / "reference.json").read_text())
    path = "H101.control_volume.properties_out[0].temperature"
    req = Sweep(
        expected_rev=0,
        driver=dict(kind="spec", path=path),
        values=[800, 805, 840],
        metric="levelized_cost",
    )
    observed = []
    collect = worker.collect

    def observe(m, spec, original, units):
        data = collect(m, spec, original, units)
        observed.append((original["product"], data["product"]))
        return data

    monkeypatch.setattr(worker, "collect", observe)
    result = worker.execute(
        "sensitivity",
        hda,
        tmp_path,
        doc.model_dump(),
        req.model_dump(exclude_unset=True),
        dict(rev=0, state_seq=0),
    )
    assert len(observed) == 2
    for first, second in observed:
        assert abs(second / first - 1) < 1e-6
    assert abs(observed[0][1] / observed[1][1] - 1) > 1e-6
    assert result.mode == "resolve"
    assert result.counts.ok == 2 and result.counts.failed == 1, result.points
    assert (
        result.points[-1].diagnostic
        and "bounds" in result.points[-1].diagnostic.message
    )
    assert result.points[0].result.value != result.points[1].result.value
    base = result.base
    assert base.status == "ok" and len(base.diagnostics) == 2
    assert all(
        d.max_scaled_residual < 1e-10 and not d.bound_violations
        for d in base.diagnostics
    )
    assert [row.unit_id for row in base.equipment] == ["H101", "C101", "C102"]
    assert all(
        {"library_default", "illustrative"} == set(v.provenance)
        for v in base.kpis.values()
    )
    errors = []

    def compare(actual, expected):
        assert len(actual) == len(expected)
        for a, b in zip(actual, expected):
            if b:
                errors.append(abs(a - b) / abs(b))
                assert errors[-1] < 1e-6, (a, b)
            else:
                assert a == 0

    def check(report):
        native = [x["native"]["value"] for x in report["equipment"]]
        compare([*native, sum(native)], ref["purchased"])
        for key, factor in [("purchased", 1), ("installed", 3)]:
            compare(
                [x[key]["value"] for x in report["equipment"]],
                [v * 816 / 603.1 * factor for v in ref["purchased"][:3]],
            )
        compare(
            [report["kpis"][k]["value"] for k in ref["kpis"]],
            list(ref["kpis"].values()),
        )
        compare(
            [report[k]["value"] for k in ("production", "working_capital")],
            [ref["production"], ref["working_capital"]],
        )
        compare(
            [x["annual_cost"]["value"] for x in report["expenses"]], ref["expenses"]
        )
        compare([x["cash"]["value"] for x in report["cash_flows"]], ref["cash"])

    check(base.model_dump())
    verification = export_python(hda, verify=True, reference_values=ref["values"])
    assert verification.verified
    run(
        str(Path(sys.executable).with_name("idaes-studio")),
        "export",
        "--project",
        str(hda),
        "--verify",
    )
    assert "idaes_studio" not in Path(verification.path).read_text()
    run(
        sys.executable,
        "-I",
        "-c",
        """
import sys,runpy,json,importlib.util
from pathlib import Path
sys.path[:]=[p for p in sys.path if not (Path(p)/"idaes_studio").exists()]
sys.meta_path[:]=[x for x in sys.meta_path if "idaes_studio" not in str(x)]
assert importlib.util.find_spec("idaes_studio") is None
script=runpy.run_path("export_flowsheet.py",run_name="__main__")
m=script["m"]
script["solve"](m)
assert len(m.fs.costing._registered_unit_costing)==3
values={k:m.find_component(k).value for k in json.loads(Path("reference.json").read_text())["values"]}
Path("export.json").write_text(json.dumps([m.tea_results,values]))
""",
    )
    exported, values = json.loads((hda / "export.json").read_text())
    check(exported)
    compare(list(values.values()), list(ref["values"].values()))
    print(
        "HDA USD_2018",
        ref["purchased"],
        "benzene before/after (mol/h)",
        observed,
        "max_relative",
        max(errors),
        "residuals",
        base.diagnostics,
        "export",
        verification,
        "CLI verified",
    )
