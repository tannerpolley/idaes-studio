"""Independent direct IDAES and discounted cash-flow reference for issue 6."""

import json
from pathlib import Path
import runpy

import pyomo.environ as pyo
from pyomo.environ import units as u
from pyomo.contrib.solver.solvers.ipopt import Ipopt
from pyomo.contrib.solver.common.results import SolutionStatus
from idaes.core import UnitModelCostingBlock
from idaes.core.util.model_statistics import degrees_of_freedom
from idaes.models.costing.SSLW import SSLWCosting, SSLWCostingData
from scipy.optimize import bisect

process = runpy.run_path("process.py")
m = process["build_model"]()
process["solve"](m)
fs = m.fs
assert degrees_of_freedom(m) == 0
flow = fs.BENZ.inlet.flow_mol_comp[0, "benzene"]
before = pyo.value(flow)
fs.costing = SSLWCosting()
names = ["H101", "C101", "C102"]
for name in names:
    unit = fs.component(name)
    unit.costing = UnitModelCostingBlock(
        flowsheet_costing_block=fs.costing,
        costing_method=SSLWCostingData.cost_fired_heater
        if name == "H101"
        else SSLWCostingData.cost_compressor,
        costing_method_arguments={"integer": False},
    )
fs.costing.cost_process()
fs.costing.initialize()
assert degrees_of_freedom(m) == 0
assert len(fs.costing._registered_unit_costing) == 3
solver = Ipopt()
solver.config.writer_config.linear_presolve = False
solver.config.solver_options.update(
    tol=1e-10,
    acceptable_tol=1e-10,
    bound_relax_factor=1e-10,
    bound_push=1e-9,
    max_iter=200,
)
assert solver.solve(m).solution_status == SolutionStatus.optimal
assert abs(pyo.value(flow) / before - 1) < 1e-6
capital = [fs.component(key).costing.capital_cost for key in names]
capital.append(fs.costing.aggregate_capital_cost)
values = {v.name: pyo.value(v) for v in capital + [flow]}
purchased = [pyo.value(u.convert(v, to_units=u.USD_2018)) for v in capital]
k = purchased[-1] * 816 / 603.1 * 3
w = k / 10
power = pyo.value(fs.C101.work_mechanical[0] + fs.C102.work_mechanical[0]) * 8
heat = pyo.value(fs.H101.heat_duty[0]) * 8
o = power * 0.08 + heat * 0.018 + 0.03 * k
q = pyo.value(flow) * 3600 * 8000


def cash(price):
    margin = price * q - o
    early = margin - 0.21 * max(margin - k / 10, 0)
    late = margin - 0.21 * max(margin, 0)
    return [-k - w] + [early] * 10 + [late] * 9 + [late + w]


def balance(price, rate):
    return sum(v / (1 + rate) ** t for t, v in enumerate(cash(price)))


kpis = dict(
    total_capex=k,
    annual_opex=o,
    annualized_capex=k * 0.08 / (1 - 1.08**-20),
    npv=balance(0.14, 0.08),
    irr=bisect(lambda r: balance(0.14, r), 0, 10),
    levelized_cost=bisect(lambda p: balance(p, 0.08), 0, 1, xtol=1e-15),
)
Path("reference.json").write_text(
    json.dumps(
        dict(
            values=values,
            purchased=purchased,
            kpis=kpis,
            production=q,
            working_capital=w,
            expenses=[power * 0.08, heat * 0.018, 0.03 * k],
            cash=cash(0.14),
        )
    )
)
