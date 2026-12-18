import numpy as np
import pytest

from idaes_studio.costing.contracts import Sweep, TornadoRun, MonteCarloRun
from idaes_studio.costing.finance import cash_model, irr, ledger
from idaes_studio.costing.schema import CostingSpec
from idaes_studio.costing.studies import study

pytestmark = pytest.mark.unit


@pytest.fixture
def data():
    return dict(
        equipment=[
            dict(
                unit_id="H101",
                label="Heater",
                method="cost_fired_heater",
                basis="purchased",
                value=100,
            )
        ],
        rates={"power": 2, "heat": 3},
        product=10,
    )


def test_ledger(spec, data):
    spec = CostingSpec.model_validate(spec).model_dump()
    report = ledger(spec, data)
    k = 100 * 816 / 603.1 * 3
    o = k * 0.03 + 8000 * (2 * 0.08 + 3 * 0.018)
    assert report["kpis"]["total_capex"]["value"] == pytest.approx(k)
    assert report["kpis"]["annual_opex"]["value"] == pytest.approx(o)
    assert report["production"]["value"] == 80000
    margin = 80000 * 0.14 - o
    cash = [row["cash"]["value"] for row in report["cash_flows"]]
    assert cash == pytest.approx(
        [-1.1 * k]
        + [margin - 0.21 * (margin - k / 10)] * 10
        + [margin * 0.79] * 9
        + [margin * 0.79 + 0.1 * k]
    )
    spec["finance"]["operating_hours"] = None
    spec["finance"]["capacity_factor"] = {"value": 0.5, "provenance": "illustrative"}
    spec["basis"]["cepci_target"]["value"] = 603.1
    spec["product"].update(metric="LCOE", unit="kWh", sale_price=None)
    spec["finance"]["discount_rate"]["value"] = 0
    result = ledger(spec, data)
    assert result["kpis"]["total_capex"]["value"] == 300
    assert result["kpis"]["levelized_cost"]["value"] == pytest.approx(
        (15 + 9 + 4380 * 0.214) / 43800
    )
    assert not result["cash_flows"] and result["kpis"]["npv"]["reason"]
    with pytest.raises(ValueError, match="Production"):
        ledger(spec, {**data, "product": 0})


def test_one_year_and_undefined(spec):
    f = spec["finance"]
    for k, v in zip(
        ("lifetime_years", "depreciation_years", "tax_rate", "discount_rate"),
        (1, 1, 0, 0.1),
    ):
        f[k]["value"] = v

    def run(price):
        return cash_model(100, 0, 20, 10, f, price, "MPSP")

    annual, price, cash, npv, rate, reason = run(14)
    assert cash == [-100, 120] and reason is None
    assert (annual, price, npv, rate) == pytest.approx((110, 13, 100 / 11, 0.2))
    assert run(7)[4] == pytest.approx(-0.5)
    assert run(0)[4] is None and run(0)[5] == "No sign change"
    assert run(None)[1] == pytest.approx(13) and run(None)[3:5] == (None, None)
    assert irr([-1, 0, 3, -1]) == (None, "Multiple sign changes")
    assert irr([-10, 0, 10])[0] == pytest.approx(0)
    f["tax_rate"]["value"] = 0.3
    assert run(1)[2] == [-100, -10]


def scenario(req, spec, data):
    spec = CostingSpec.model_validate(spec).model_dump()
    base = dict(rev=4, state_seq=10, costing=spec, diagnostics=[], **ledger(spec, data))
    return study(req, base, data, {}, lambda *_: pytest.fail("Unexpected solve"))


POWER = dict(kind="assumption", path="utilities.power.rate")
FIXED = dict(kind="assumption", path="finance.fixed_om_fraction")


def test_sensitivity_and_tornado(spec, data):
    common = dict(expected_rev=4, metric="annual_opex")
    req = Sweep(**common, driver=POWER, values=[0.1, -0.1, 0.08])
    result = scenario(req, spec, data)
    assert result["mode"] == "algebraic" and [
        p["status"] for p in result["points"]
    ] == ["ok", "failed", "ok"]
    assert result["points"][0]["result"]["value"] - result["points"][2]["result"][
        "value"
    ] == pytest.approx(320)
    factors = [
        dict(driver=FIXED, low=0.01, high=0.04),
        dict(driver=POWER, low=0, high=0.15),
        dict(driver=dict(kind="assumption", path="finance.tax_rate"), low=0, high=1),
    ]
    tornado = scenario(TornadoRun(**common, factors=factors), spec, data)
    assert [row["driver_index"] for row in tornado["rows"]] == [1, 0, 2]
    assert tornado["rows"][0]["swing"] == pytest.approx(2400)
    assert tornado["rows"][-1]["swing"] is None
    assert tornado["points"][1]["values"] == [0.04, 0.08, 0.21]
    assert tornado["counts"]["requested"] == 6
    factors[0]["high"] = 0.02
    with pytest.raises(ValueError, match="bracket"):
        scenario(TornadoRun(**common, factors=factors), spec, data)


def test_monte_carlo(spec, data):
    req = MonteCarloRun(
        expected_rev=4,
        metric="annual_opex",
        samples=12,
        seed=42,
        bins=3,
        inputs=[
            dict(driver=POWER, distribution=dict(kind="normal", mean=0, std=0.1)),
            dict(
                driver=FIXED,
                distribution=dict(kind="triangular", low=0, mode=0.02, high=0.04),
            ),
            dict(
                driver=dict(kind="assumption", path="product.sale_price"),
                distribution=dict(kind="uniform", low=1, high=2),
            ),
        ],
    )
    result = scenario(req, spec, data)
    rng = np.random.default_rng(42)
    price = rng.normal(0, 0.1, 12)
    fixed = rng.triangular(0, 0.02, 0.04, 12)
    sale = rng.uniform(1, 2, 12)
    np.testing.assert_array_equal(
        [p["values"] for p in result["points"]], np.column_stack([price, fixed, sale])
    )
    costs = (price * 16000 + 432 + fixed * 300 * 816 / 603.1)[price >= 0]
    assert result["counts"] == dict(
        requested=12, ok=len(costs), failed=12 - len(costs), undefined=0, not_run=0
    )
    assert 0 < len(costs) < 12
    assert list(result["stats"].values()) == pytest.approx(
        [*np.percentile(costs, [10, 50, 90]), costs.mean(), costs.std()]
    )
    assert [b["count"] for b in result["histogram"]] == np.histogram(costs, 3)[
        0
    ].tolist()
    req.inputs[0].distribution.mean = -100
    result = scenario(req, spec, data)
    assert (
        result["counts"]["failed"] == 12
        and result["stats"] is None
        and result["histogram"] == []
    )
    req.metric = "irr"
    req.inputs = req.inputs[-1:]
    req.inputs[0].distribution.low = 0
    req.inputs[0].distribution.high = 0.00001
    assert scenario(req, spec, data)["counts"]["undefined"] == 12


def test_sale_price_provenance_is_not_capital_provenance(spec, data):
    spec["product"]["sale_price"].update(
        provenance="user_supplied", source="2022 contract"
    )
    kpis = ledger(spec, data)["kpis"]
    assert "user_supplied" in kpis["npv"]["provenance"]
    assert "user_supplied" in kpis["irr"]["provenance"]
    for key in ("total_capex", "levelized_cost", "annual_opex"):
        assert "user_supplied" not in kpis[key]["provenance"]


def test_resolve_cache_and_timeout(spec, data):
    spec = CostingSpec.model_validate(spec).model_dump()
    base = dict(rev=4, state_seq=10, costing=spec, diagnostics=[], **ledger(spec, data))
    driver = dict(kind="spec", path="U.area")
    request = Sweep(
        expected_rev=4, metric="levelized_cost", driver=driver, values=[1, 2, 2, 3, 4]
    )
    calls = []

    def resolve(draft, changes):
        value = changes["U.area"]
        calls.append(value)
        if value == 3:
            return None, [dict(code="timeout", message="Solve time limit")]
        return {**data, "product": value * 10}, []

    result = study(request, base, data, {"U.area": 1}, resolve)
    assert calls == [2, 3]
    assert [p["status"] for p in result["points"]] == [
        "ok",
        "ok",
        "ok",
        "failed",
        "not_run",
    ]
    assert result["points"][1]["result"]["value"] == pytest.approx(
        result["points"][0]["result"]["value"] / 2
    )
    assert result["points"][3]["diagnostic"]["code"] == "timeout"


@pytest.mark.parametrize("interrupt", [None, TimeoutError, KeyboardInterrupt])
def test_case_exception_preserves_points(spec, data, interrupt):
    spec = CostingSpec.model_validate(spec).model_dump()
    base = dict(rev=4, state_seq=10, costing=spec, diagnostics=[], **ledger(spec, data))
    request = Sweep(
        expected_rev=4,
        metric="levelized_cost",
        driver=dict(kind="spec", path="U.area"),
        values=[1, 2, 3],
    )

    def resolve(draft, changes):
        if interrupt:
            raise interrupt()
        return {3: data}[changes["U.area"]], []

    result = study(request, base, data, {"U.area": 1}, resolve)
    points = result["points"]
    assert [p["status"] for p in points] == [
        "ok",
        "failed",
        "not_run" if interrupt else "ok",
    ]
    assert result["counts"] == dict(
        requested=3,
        ok=1 if interrupt else 2,
        failed=1,
        undefined=0,
        not_run=int(bool(interrupt)),
    )
    failed = points[1]
    assert failed["result"]["value"] is None
    assert failed["result"]["units"] == points[0]["result"]["units"]
    assert failed["result"]["provenance"] == points[0]["result"]["provenance"]
    assert failed["diagnostic"]["stage"] == "scenario"
    assert (
        failed["diagnostic"]["code"]
        == {
            None: "INVALID_CASE",
            TimeoutError: "timeout",
            KeyboardInterrupt: "cancelled",
        }[interrupt]
    )
    assert failed["diagnostic"]["message"] == failed["result"]["reason"]
