import subprocess
import sys

import pytest
from pydantic import ValidationError
import pyomo.environ as pyo
from idaes.core import FlowsheetBlock, UnitModelBlock
from pyomo.core.base.units_container import UnitsError

from idaes_studio.costing import packages
from idaes_studio.costing.builder import rates, prepare, resolve_arguments
from idaes_studio.costing.schema import CostingSpec
from idaes_studio.workspace import (
    load_flowsheet,
    dump_flowsheet,
    compute_struct_hash,
    generate_python,
)

pytestmark = pytest.mark.component


def test_lightweight_schema_and_legacy(hda):
    subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys, idaes_studio.costing.facade; assert not {'idaes','pyomo','watertap','prommis'} & sys.modules.keys()",
        ],
        check=True,
    )
    doc = load_flowsheet(hda)
    assert load_flowsheet(dump_flowsheet(doc)) == doc
    legacy = doc.model_copy(update={"costing": None})
    assert compute_struct_hash(doc) == compute_struct_hash(legacy)
    assert "CostingBlock" not in generate_python(legacy)


@pytest.mark.parametrize(
    "path,value",
    [
        ("scope.provenance", "user_supplied"),
        ("units.C101.provenance", "library_default"),
        ("product.sale_price.value", float("nan")),
        ("finance.tax_rate.value", 1),
        ("finance.depreciation_years.value", 3.5),
        ("finance.lifetime_years.value", 5),
        ("finance.capacity_factor", {"value": 0.9, "provenance": "illustrative"}),
        ("finance.installation.factor.value", 0.9),
        ("finance.operating_hours.value", 0),
        ("product.metric", "LCOW"),
        ("product.target", "x + y"),
        ("package", "custom.foo"),
        ("units.C101.kwargs.integer", {}),
        ("units.H101.method", "__import__"),
        ("basis.base_year", 2024),
        ("basis.target_year", 2018),
        ("basis.target_year", 2026),
        ("basis.cepci_base.value", 0),
        ("utilities.heat.rate.value", -1),
        ("extra", 1),
        ("utilities.power.terms", [dict(target="H101.heat_duty[0]", sign=1)]),
    ],
)
def test_reject_invalid_documents(spec, path, value):
    data = spec
    *parts, key = path.split(".")
    for part in parts:
        data = data[part]
    data[key] = value
    with pytest.raises(ValidationError):
        CostingSpec.model_validate(spec)


def test_index_and_price_sources(spec):
    spec["basis"].update(
        target_year=2025, cepci_target=dict(value=1700, provenance="illustrative")
    )
    with pytest.raises(ValidationError):
        CostingSpec.model_validate(spec)
    spec["basis"]["cepci_target"]["source"] = "Vendor forecast 2025"
    spec["product"]["sale_price"]["provenance"] = "user_supplied"
    with pytest.raises(ValidationError, match="target year"):
        CostingSpec.model_validate(spec)
    spec["product"]["sale_price"]["source"] = "2025 contract"
    assert CostingSpec.model_validate(spec).basis.target_year == 2025


def test_classified_optional_discovery(monkeypatch, tmp_path):
    monkeypatch.setattr(packages.util, "find_spec", lambda _: None)
    info, _ = packages.probe("watertap", tmp_path, {})
    assert not info["available"] and "Missing" in info["reason"] and not info["methods"]
    monkeypatch.setattr(packages.util, "find_spec", lambda _: True)

    def broken(name):
        raise ImportError("broken dependency")

    monkeypatch.setattr(packages, "import_module", broken)
    assert "Import failed" in packages.probe("prommis", tmp_path, {})[0]["reason"]
    monkeypatch.setattr(packages, "import_module", lambda _: object())
    assert (
        "Incompatible version" in packages.probe("watertap", tmp_path, {})[0]["reason"]
    )


def test_methods_and_currency(spec, tmp_path):
    info, (_, methods) = packages.probe("idaes_sslw", tmp_path, {})
    assert len(info["methods"]) == 10 and "cost_pressure_changer" not in methods
    assert info["version"] and info["base_year"] == 2018
    assert len(packages.indices()) == 34
    hx = methods["cost_heat_exchanger"]
    assert (
        resolve_arguments(None, hx, dict(tube_length="TwelveFoot"), "idaes_sslw")[
            "tube_length"
        ].value
        == "12ft"
    )
    for kwargs in [dict(tube_length="12ft"), dict(integer=1), dict(callback="eval")]:
        with pytest.raises(ValueError):
            resolve_arguments(None, hx, kwargs, "idaes_sslw")
    m = pyo.ConcreteModel()
    m.fs = FlowsheetBlock(dynamic=False)
    with pytest.raises(ValueError, match="Missing unit"):
        prepare(m, spec, methods)
    m.fs.H101 = UnitModelBlock()
    with pytest.raises(ValueError, match="Incompatible"):
        prepare(m, spec, methods)
    spec["basis"]["cepci_base"]["value"] = 500
    with pytest.raises(ValueError, match="registered"):
        prepare(m, spec, methods)


def test_bad_physical_inputs(spec):
    m = pyo.ConcreteModel()
    m.fs = FlowsheetBlock(dynamic=False)
    m.fs.x = pyo.Var(initialize=2, units=pyo.units.mol / pyo.units.s)
    m.fs.y = pyo.Var(initialize=-1000, units=pyo.units.W)
    spec["product"]["target"] = "x"
    spec["utilities"].pop("heat")
    term = dict(target="y", sign=1)
    spec["utilities"]["power"]["terms"] = [term]
    with pytest.raises(ValueError, match="signed rate"):
        rates(m, spec)
    term["sign"] = -1
    assert rates(m, spec)["rates"]["power"] == pytest.approx(1)
    spec["utilities"]["power"]["unit"] = "mol"
    with pytest.raises(UnitsError):
        rates(m, spec)
    spec["utilities"].clear()
    m.fs.x.set_value(0)
    with pytest.raises(ValueError, match="Nonpositive"):
        rates(m, spec)
    spec["product"]["target"] = "missing"
    with pytest.raises(ValueError, match="scalar"):
        rates(m, spec)


def test_failed_solve_retains_evidence(monkeypatch, spec):
    from types import SimpleNamespace
    from idaes_studio.costing import worker
    from idaes_studio.costing.finance import ledger

    m = pyo.ConcreteModel()
    m.x = pyo.Var(initialize=3, bounds=(0, 2))
    m.balance = pyo.Constraint(expr=m.x == 1)
    m._studio_hooks = None
    run = SimpleNamespace(
        status="failed", termination_condition="infeasible", error=None
    )
    passed = []

    def solve(*_args, options, **_kwargs):
        passed.append(options)
        return run

    monkeypatch.setattr(worker, "run_solve_pipeline", solve)
    doc = SimpleNamespace(solver={}, mode="simulate", initialization={})
    data, diagnostics, partial = worker.solve(m, doc, spec, None, None, [])
    doc.solver = {"bound_relax_factor": 0, "tol": 1, "options": {"tol": 1e-9}}
    worker.solve(m, doc, spec, None, None, [])
    assert passed == [{}, {"bound_relax_factor": 0, "tol": 1e-9}]
    assert data is None and diagnostics[0]["worst_equation"] == "balance"
    assert (
        diagnostics[0]["max_scaled_residual"] == 2
        and diagnostics[0]["bound_violations"] == 1
    )
    result = ledger(spec, partial, failure=diagnostics[0]["message"])
    assert result["status"] == "failed" and all(
        v["value"] is None and v["reason"] for v in result["kpis"].values()
    )


@pytest.mark.parametrize(
    "path",
    [
        "scope",
        "product",
        "units.C101",
        "product.sale_price",
        "utilities.power.rate",
        "finance.discount_rate",
        "finance.installation.factor",
    ],
)
def test_caller_cannot_claim_library_default(spec, path):
    item = spec
    for part in path.split("."):
        item = item[part]
    item.update(provenance="library_default", source="Claimed default 2022")
    if path == "product.sale_price":
        item["value"] = 999
    with pytest.raises(ValidationError, match="library_default"):
        CostingSpec.model_validate(spec)


def test_capacity_factor_wire_shape(spec):
    finance = spec["finance"]
    finance.pop("operating_hours")
    finance["capacity_factor"] = dict(value=0.9, provenance="illustrative")
    result = CostingSpec.model_validate(spec).model_dump(mode="json")
    assert "operating_hours" not in result["finance"]
    assert result["finance"]["capacity_factor"] == finance["capacity_factor"]


def test_custom_registered_flow_rejected(spec):
    from idaes.models.costing.SSLW import SSLWCosting
    from idaes_studio.costing.builder import attach, collect

    u = pyo.units
    m = pyo.ConcreteModel()
    m.fs = FlowsheetBlock(dynamic=False)
    m.fs.U = b = UnitModelBlock()
    b.power = pyo.Param(initialize=1, mutable=True, units=u.kW)
    b.flow = pyo.Param(initialize=1, mutable=True, units=u.mol / u.s)
    spec.update(
        package="custom", units={"U": dict(method="purchase", kwargs={})}, utilities={}
    )
    spec["product"]["target"] = "U.flow"

    def purchase(block):
        cost = block.costing_package
        block.capital_cost = pyo.Var(initialize=1, bounds=(0, None), units=u.USD_2018)
        block.capital_cost_constraint = pyo.Constraint(
            expr=block.capital_cost == 1 * u.USD_2018
        )
        cost.register_flow_type("electricity", 0.08 * u.USD_2018 / u.kWh)
        cost.cost_flow(b.power, "electricity")

    attach(m, spec, SSLWCosting, {"purchase": purchase})
    with pytest.raises(ValueError, match="no operating flows"):
        collect(m, spec, rates(m, spec), ["U"])


def test_target_labels_distinguish_units_and_components():
    from idaes_studio.costing.worker import targets

    m = pyo.ConcreteModel()
    m.fs = FlowsheetBlock(dynamic=False)
    for name in ("C101", "C102"):
        b = UnitModelBlock()
        setattr(m.fs, name, b)
        b.flow_mol_comp = pyo.Var(
            [0], ["benzene", "water"], initialize=1, units=pyo.units.mol / pyo.units.s
        )
    labels = [t["label"] for t in targets(m, {})]
    assert len(set(labels)) == 4
    assert "C101 · flow mol comp (0, benzene)" in labels
