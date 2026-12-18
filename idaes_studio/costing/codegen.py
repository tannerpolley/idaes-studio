"""Render the exact calculation functions without importing a solver or project."""

import ast
from inspect import getsource
from pathlib import Path
from pprint import pformat


def definitions(path, *names):
    """Extract self-contained functions and constants from worker-only modules."""
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    parts = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and (not names or node.name in names):
            parts.append(ast.get_source_segment(source, node))
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id in names for t in node.targets
        ):
            parts.append(ast.get_source_segment(source, node))
    return "\n\n".join(parts)


def check_export(doc, root):
    hooks = root / "hooks.py"
    if doc.costing and hooks.is_file():
        if any(
            isinstance(n, ast.FunctionDef) and n.name == "build_model"
            for n in ast.parse(hooks.read_text()).body
        ):
            raise ValueError("Costing export does not support hooks.build_model")


def render_costing(doc):
    if doc.costing is None:
        return "", ""
    from . import finance

    here = Path(__file__).parent
    selected = {
        "idaes_sslw": """from idaes.models.costing.SSLW import SSLWCosting as Costing, SSLWCostingData
METHODS = {name: getattr(SSLWCostingData, name) for name in SSLW_METHODS}""",
        "watertap": """from watertap.costing import WaterTAPCosting as Costing
METHODS = {"default": None}""",
        "prommis": """from prommis.uky.costing.ree_plant_capcost import QGESSCosting as Costing, QGESSCostingData
METHODS = {"get_REE_costing": QGESSCostingData.get_REE_costing}""",
        "custom": "from custom.costing import Costing, METHODS",
    }[doc.costing.package]
    return (
        f"""
# FlowsheetCostingBlock is the interface. Use the selected concrete implementation.
import ast
import re
from inspect import Parameter, signature
from enum import Enum
from pyomo.environ import units
from pyomo.contrib.pynumero.asl import AmplInterface
from idaes.core import FlowsheetCostingBlock, UnitModelCostingBlock
from idaes.core import UnitModelBlockData
from idaes.core.base.costing_base import FlowsheetCostingBlockData, register_idaes_currency_units
from idaes.core.scaling import AutoScaler
from idaes.core.util.model_statistics import degrees_of_freedom

if hasattr(hooks, "build_model"):
    raise ValueError("Costing export does not support hooks.build_model")
register_idaes_currency_units()
{definitions(here.parent / "workspace/units_parse.py", "_UNIT_NAMES", "_unit_expression", "parse_units")}
{definitions(here.parent / "kernel/specs.py", "find_target")}
{definitions(here / "packages.py", "SSLW_METHODS", "allowed_keys", "arguments", "compatible")}
{selected}
{getsource(finance)}
{definitions(here / "builder.py")}

COSTING = {pformat(doc.costing.model_dump(), sort_dicts=False)}

def _cost_report(m,solver,results):
    original = rates(m,COSTING)
    if not hasattr(m,"tea_results"):
        attach(m,COSTING,Costing,METHODS)
        results = solver.solve(m)
        if results.solution_status != SolutionStatus.optimal:
            raise RuntimeError(str(results.termination_condition))
    native = collect(m,COSTING,original,{list(doc.units)!r})
    m.tea_results = dict(costing=COSTING, **ledger(COSTING,native))
    for item in m.tea_results["equipment"]:
        print(item["label"],item["basis"],item["native"])
    for item in m.tea_results["expenses"]:
        print(item["label"],item["annual_cost"])
    for name,amount in m.tea_results["kpis"].items():
        print(name,amount)
    return results

""",
        "    results = _cost_report(m, solver, results)",
    )
