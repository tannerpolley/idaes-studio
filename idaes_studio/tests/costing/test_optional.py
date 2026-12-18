"""Run the package's real correlations when the corresponding binding is installed."""

import importlib.util

import pyomo.environ as pyo
from pyomo.contrib.solver.solvers.ipopt import Ipopt
from pyomo.contrib.solver.common.results import SolutionStatus
from idaes.core import FlowsheetBlock, UnitModelBlock
import pytest

from idaes_studio.costing.builder import attach, collect, rates
from idaes_studio.costing.packages import probe
from idaes_studio.costing.finance import ledger
from idaes_studio.costing.schema import CostingSpec


@pytest.mark.solver
@pytest.mark.parametrize("name", ["watertap", "prommis"])
def test_installed_package(name, spec, tmp_path):
    if importlib.util.find_spec(name) is None:
        pytest.skip(f"{name} not installed")
    m = pyo.ConcreteModel()
    m.fs = FlowsheetBlock(dynamic=False)
    m.fs.U = b = UnitModelBlock()
    b.flow = pyo.Var(initialize=1, units=pyo.units.mol / pyo.units.s)
    b.balance = pyo.Constraint(expr=b.flow == 1 * pyo.units.mol / pyo.units.s)
    spec["finance"]["installation"].update(
        kind="package", factor=dict(value=1, provenance="illustrative")
    )
    spec["product"]["target"] = "U.flow"
    if name == "prommis":
        b.power = pyo.Param(initialize=589, mutable=True, units=pyo.units.hp)
        method = "get_REE_costing"
        kwargs = dict(
            source=1, cost_accounts=["1.3"], scaled_param=dict(target="U.power")
        )
        expected = 1922101 * 603.1 / 541.7
    else:
        from watertap.costing.unit_models.reverse_osmosis import cost_reverse_osmosis

        b.area = pyo.Param(initialize=10, mutable=True, units=pyo.units.m**2)
        b.default_costing_method = cost_reverse_osmosis
        method = "default"
        kwargs = {}
        expected = 30 * 10 * 2
    spec.update(
        package=name,
        units={"U": dict(method=method, kwargs=kwargs, provenance="illustrative")},
        utilities={},
    )
    spec = CostingSpec.model_validate(spec).model_dump()
    info, handles = probe(name, tmp_path, {"U": b})
    assert info["available"], info
    solver = Ipopt()
    assert solver.solve(m).solution_status == SolutionStatus.optimal
    original = rates(m, spec)
    assert attach(m, spec, *handles) == (0, 0)
    assert solver.solve(m).solution_status == SolutionStatus.optimal
    native = collect(m, spec, original, ["U"])
    result = ledger(spec, native)
    assert native["equipment"][0]["value"] == pytest.approx(expected, rel=1e-6)
    assert result["equipment"][0]["purchased"]["value"] is None
    assert result["kpis"]["total_capex"]["value"] == pytest.approx(
        expected * 816 / 603.1 * (2.97 if name == "prommis" else 1)
    )
    if name == "watertap":
        assert pyo.value(m.fs.costing.utilization_factor) == pytest.approx(8000 / 8766)
        assert result["expenses"][0]["annual_cost"]["value"] > 0
