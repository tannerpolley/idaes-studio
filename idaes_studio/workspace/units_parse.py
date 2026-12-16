#################################################################################
# The Institute for the Design of Advanced Energy Systems Integrated Platform
# Framework (IDAES IP) was produced under the DOE Institute for the
# Design of Advanced Energy Systems (IDAES).
#
# Copyright (c) 2018-2026 by the software owners: The Regents of the
# University of California, through Lawrence Berkeley National Laboratory,
# National Technology & Engineering Solutions of Sandia, LLC, Carnegie Mellon
# University, West Virginia University Research Corporation, et al.
# All rights reserved.  Please see the files COPYRIGHT.md and LICENSE.md
# for full copyright and license information.
#################################################################################
"""Small expression grammar shared by config resolution and Python export."""

import ast
import re

from pyomo.environ import units

_UNIT_NAMES = frozenset("""
    dimensionless percent s ms min h hr day year K degR mol mmol kmol
    kg g mg lb m cm mm km ft inch L mL Pa kPa MPa bar mbar atm psi
    J kJ MJ GJ W kW MW GW Wh kWh Btu cal kcal N kN A cd V Hz rad
""".split())


def _unit_expression(expression: str, *, render: bool):
    if (
        not isinstance(expression, str)
        or len(expression) > 256
        or not re.fullmatch(r"[A-Za-z0-9*/() +\-]+", expression)
    ):
        raise ValueError(f"Invalid unit expression {expression!r}")
    try:
        root = ast.parse(expression.strip(), mode="eval").body
    except SyntaxError as exc:
        raise ValueError(f"Invalid unit expression {expression!r}") from exc

    def visit(node):
        if isinstance(node, ast.Name) and node.id in _UNIT_NAMES:
            return f"u.{node.id}" if render else getattr(units, node.id)
        if isinstance(node, ast.BinOp):
            left = visit(node.left)
            if isinstance(node.op, ast.Pow):
                power = node.right
                sign = 1
                if isinstance(power, ast.UnaryOp) and isinstance(power.op, ast.USub):
                    sign, power = -1, power.operand
                if (
                    isinstance(power, ast.Constant)
                    and type(power.value) is int
                    and power.value <= 32
                ):
                    exponent = sign * power.value
                    return f"({left} ** {exponent})" if render else left**exponent
            if isinstance(node.op, (ast.Mult, ast.Div)):
                right = visit(node.right)
                if isinstance(node.op, ast.Mult):
                    return f"({left} * {right})" if render else left * right
                return f"({left} / {right})" if render else left / right
        raise ValueError(f"Unsupported unit expression {expression!r}")

    return visit(root)


def parse_units(expression: str):
    """Return a Pyomo unit or product of units without evaluating Python."""
    return _unit_expression(expression, render=False)


def render_units(expression: str) -> str:
    """Render only validated operators and names, with explicit grouping."""
    return _unit_expression(expression, render=True)
