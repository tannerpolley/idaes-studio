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
"""Read-only, paginated Pyomo views. No model objects cross the kernel boundary."""

from dataclasses import dataclass
import math

import pyomo.environ as pyo
from pyomo.common.collections import ComponentMap
from pyomo.core.base.units_container import UnitsError
from pyomo.core.expr.visitor import identify_variables
from pyomo.network import Arc, Port

from idaes.core import UnitModelBlockData
from idaes.core.scaling.util import get_scaling_factor
from idaes.core.util.expr_doc import to_latex
from idaes.core.util.model_statistics import (
    degrees_of_freedom,
    greybox_block_set,
)
from idaes_studio.contracts.diagnostics import (
    EquationInfo,
    ModelProjection,
    StreamInfo,
    VariableInfo,
)
from idaes_studio.contracts.mcp_io import InspectModelOutput
from idaes_studio.kernel.specs import decision_targets


def equality_incidence(model):
    """Cache active equality -> variable incidence per model structure.

    Reuses the cached map as long as the exact set of active equality objects
    is unchanged (every structural edit builds a fresh ConcreteModel).
    """
    eqs = [
        con
        for con in model.component_data_objects(pyo.Constraint, active=True)
        if con.equality
    ]
    key = tuple(id(con) for con in eqs)
    cached = getattr(model, "_studio_eq_incidence", None)
    if cached is not None and cached[0] == key:
        return cached[1]
    inc = [
        (con, tuple(identify_variables(con.body, include_fixed=True)))
        for con in eqs
    ]
    try:
        setattr(model, "_studio_eq_incidence", (key, inc))
    except Exception:
        pass
    return inc


def variable_incidence(model):
    """Index all active constraints, including inequalities and fixed variables."""
    constraints = list(model.component_data_objects(pyo.Constraint, active=True))
    key = tuple(map(id, constraints))
    cached = getattr(model, "_studio_var_incidence", None)
    if cached is not None and cached[0] == key:
        return cached[1]
    incidence = ComponentMap()
    for con in constraints:
        for var in identify_variables(con.body, include_fixed=True):
            incidence.setdefault(var, []).append(con.name)
    # Retain constraints so their ids cannot be reused while the key is cached.
    model._studio_var_incidence = (key, incidence, constraints)
    return incidence


def _owner(component):
    fs = getattr(component.model(), "fs", None)
    block = component.parent_block()
    owner = None
    while block is not None:
        if block is fs:
            return owner
        if owner is None and isinstance(block, UnitModelBlockData):
            owner = block.local_name
        block = block.parent_block()
    return None


def model_dof(model):
    """Fast DOF using cached active equality incidence (handles grey-box blocks)."""
    if greybox_block_set(model):
        try:
            return degrees_of_freedom(model)
        except AttributeError:
            if not any(not hasattr(b, "inputs") for b in greybox_block_set(model)):
                raise
    inc = equality_incidence(model)
    free = {id(v) for _, vs in inc for v in vs if not v.fixed}
    return len(free) - len(inc)


def _number(expr):
    try:
        number = float(pyo.value(expr, exception=False))
    except (ArithmeticError, RuntimeError, TypeError, ValueError):
        # External functions raise RuntimeError outside their domain.
        return None
    return number if math.isfinite(number) else None


def _units(expr):
    if hasattr(expr, "get_units"):
        unit = expr.get_units()
        return None if unit is None else str(unit)
    try:
        unit = pyo.units.get_units(expr)
        return None if unit is None else str(unit)
    except (ArithmeticError, TypeError, ValueError, UnitsError):
        return None


def _objective_units(objective):
    """Pyomo reports an expression without declared units as dimensionless."""
    units = _units(objective.expr)
    return None if units == "dimensionless" else units


def _metadata(component, origins):
    """S0 calls Studio-owned components 'workspace' and stores file:line as source."""
    tag = (origins or {}).get(component.name, {})
    if isinstance(tag, str):
        tag = {"origin": "code", "source": tag}
    origin = tag.get("origin", "workspace")
    return dict(
        name=component.name,
        origin="workspace" if origin == "studio" else origin,
        source=tag.get("source"),
        scaling_factor=_number(get_scaling_factor(component)),
    )


def active_bound(var):
    value = _number(var)

    def at(bound):
        return (
            value is not None
            and bound is not None
            and math.isclose(value, bound, abs_tol=1e-8)
        )

    lower, upper = at(var.lb), at(var.ub)
    return "both" if lower and upper else "lb" if lower else "ub" if upper else None


def _variable(var, origins, incidence):
    return VariableInfo(
        **_metadata(var, origins),
        unit=_owner(var) if incidence is not None else None,
        equations=incidence.get(var, []) if incidence is not None else None,
        value=_number(var),
        fixed=var.fixed,
        units=_units(var),
        lb=_number(var.lb),
        ub=_number(var.ub),
        active_bound=active_bound(var),
    )


def equation_values(con):
    """Return evaluated body, bounds and absolute distance to feasibility."""
    body = _number(con.body)
    lb, ub = _number(con.lower), _number(con.upper)
    if (
        body is None
        or (con.lower is not None and lb is None)
        or (con.upper is not None and ub is None)
    ):
        return body, lb, ub, None
    return (
        body,
        lb,
        ub,
        max(
            0.0, lb - body if lb is not None else 0, body - ub if ub is not None else 0
        ),
    )


def _latex(con):
    # Stop counting early, even for a deep tree or repeated named expressions.
    stack = [con.expr]
    for _ in range(2000):
        if not stack:
            break
        stack.extend(getattr(stack.pop(), "args", ()))
    if stack:
        return r"\text{Expression exceeds 2000 nodes}", True
    try:
        # SymPy evaluates a relational expression to True/False. Render each side.
        body = to_latex(con.body)["latex_expr"]
        if con.equality:
            return body + " = " + to_latex(con.lower)["latex_expr"], False
        if con.lower is not None:
            body = to_latex(con.lower)["latex_expr"] + r" \le " + body
        if con.upper is not None:
            body += r" \le " + to_latex(con.upper)["latex_expr"]
        return body, False
    except Exception:  # Third-party expression types need not support SymPy.
        return r"\text{Equation cannot be displayed.}", True


def _equation(con, origins, full, dual):
    body, lb, ub, residual = equation_values(con)
    latex, truncated = _latex(con) if full else (None, False)
    return (
        EquationInfo(
            **_metadata(con, origins),
            unit=_owner(con) if full else None,
            variables=(
                [v.name for v in identify_variables(con.body, include_fixed=True)]
                if full
                else None
            ),
            # Limits and prices of inequalities need their basis in every view.
            units=_units(con.body) if full or not con.equality else None,
            active=con.active,
            lb=lb,
            ub=ub,
            residual=residual,
            dual=_number(dual.get(con)),
            latex=latex,
            latex_truncated=truncated,
        ),
        body,
    )


_STREAM_FIELDS = (
    "flow_mol",
    "flow_mol_comp",
    "flow_mol_phase",
    "flow_mol_phase_comp",
    "temperature",
    "pressure",
    "vapor_frac",
    "phase_frac",
    "mole_frac_comp",
    "enth_mol",
    "enth_mol_phase",
    "flow_mass",
    "flow_mass_comp",
    "flow_mass_phase",
    "flow_mass_phase_comp",
    "flow_vol",
    "flow_vol_phase",
    "conc_mass_comp",
    "conc_mass_phase_comp",
    "mass_frac_comp",
    "mass_frac_phase_comp",
    "enth_mass",
    "enth_mass_phase",
)


def _derive_molar_properties(stream):
    values, units = stream.values, stream.units
    flows = {
        key: value
        for key, value in values.items()
        if key.startswith("flow_mol_comp[") and value is not None
    }
    total = values.get("flow_mol")
    if total is None and flows:
        total = values["flow_mol"] = sum(flows.values())
        first = next(iter(flows))
        if first in units:
            units["flow_mol"] = units[first]
    if total and total > 0:
        for key, flow in flows.items():
            fraction = key.replace("flow_mol_comp", "mole_frac_comp", 1)
            if fraction not in values:
                values[fraction] = flow / total
                units.setdefault(fraction, "dimensionless")

    if "enth_mol" in values:
        return
    phases = [key for key in values if key.startswith("enth_mol_phase[")]
    if not phases or any(values[key] is None for key in phases):
        return
    weights = [
        values.get(key.replace("enth_mol_phase", "phase_frac", 1)) for key in phases
    ]
    if None not in weights:
        values["enth_mol"] = sum(w * values[k] for w, k in zip(weights, phases))
    elif len(phases) == 1:
        values["enth_mol"] = values[phases[0]]
    else:
        return
    if phases[0] in units:
        units["enth_mol"] = units[phases[0]]


def _derive_mass_properties(stream):
    values, units = stream.values, stream.units
    for prefix in ("flow_mass_phase_comp[", "flow_mass_comp["):
        keys = [key for key in values if key.startswith(prefix)]
        if keys and all(values[key] is not None for key in keys):
            break
    else:
        return
    flows = {}
    for key in keys:
        component = key[len(prefix) : -1].split(",")[-1]
        flows[component] = flows.get(component, 0) + values[key]
    if values.get("flow_mass") is None:
        values["flow_mass"] = sum(flows.values())
        if keys[0] in units:
            units["flow_mass"] = units[keys[0]]
    if values["flow_mass"] > 0:
        for component, flow in flows.items():
            key = f"mass_frac_comp[{component}]"
            values.setdefault(key, flow / values["flow_mass"])
            units.setdefault(key, "dimensionless")


def _stream(obj):
    if obj.ctype is Arc:
        src, dst = obj.ports
        port = src
    else:
        src = dst = port = obj
    stream = StreamInfo(name=obj.name, source=src.name, destination=dst.name)
    members = dict(port.vars)
    # Read already-built state properties only. getattr() on an IDAES state block
    # can lazily add new variables and constraints, mutating the live model.
    first = next(port.iter_vars(), None)
    if first is not None:
        state = first.parent_block()
        for key in _STREAM_FIELDS:
            component = state.component(key)
            if component is not None:
                members.setdefault(key, component)
    for name, component in members.items():
        if name.startswith("_dummy"):
            continue
        for idx, data in component.items():
            indices = idx if isinstance(idx, tuple) else (() if idx is None else (idx,))
            if indices and indices[0] == 0:
                indices = indices[1:]
            key = name + ("[" + ",".join(map(str, indices)) + "]" if indices else "")
            stream.values[key] = _number(data)
            units = _units(data)
            if units:
                stream.units[key] = units
    _derive_molar_properties(stream)
    _derive_mass_properties(stream)
    if "phase_frac[Vap]" in stream.values:
        stream.values.setdefault("vapor_frac", stream.values["phase_frac[Vap]"])
    elif (
        stream.values.get("flow_mol")
        and stream.values.get("flow_mol_phase[Vap]") is not None
    ):
        if stream.units.get("flow_mol") == stream.units.get("flow_mol_phase[Vap]"):
            stream.values.setdefault(
                "vapor_frac",
                stream.values["flow_mol_phase[Vap]"] / stream.values["flow_mol"],
            )
    if "vapor_frac" in stream.values:
        stream.units.setdefault("vapor_frac", "dimensionless")
    return stream


def _type_id(block):
    cls = next(
        (c for c in type(block).__mro__ if "_ComponentDataClass" in vars(c)),
        type(block),
    )
    return f"{cls.__module__}:{cls.__qualname__}"


def _topology(model):
    flowsheet = getattr(model, "fs", model)
    units = {}
    for block in flowsheet.component_data_objects(pyo.Block, descend_into=False):
        ports = [
            p.local_name for p in block.component_data_objects(Port, descend_into=False)
        ]
        if isinstance(block, UnitModelBlockData) or ports:
            units[block.local_name] = {
                "type_id": _type_id(block),
                "ports": ports,
            }
    return {
        "units": units,
        "arcs": {
            a.local_name: {"source": a.ports[0].name, "destination": a.ports[1].name}
            for a in flowsheet.component_data_objects(Arc, descend_into=False)
        },
        "kpis": {
            o.name: _number(o)
            for o in model.component_data_objects(pyo.Objective, active=True)
        },
        "kpi_units": {
            o.name: _objective_units(o)
            for o in model.component_data_objects(pyo.Objective, active=True)
        },
        "decision_targets": decision_targets(model),
    }


def _matches(obj, filters):
    for key, value in filters.items():
        if key in ("name", "query"):
            if value.casefold() not in obj.name.casefold():
                return False
        elif key == "names" and obj.name not in value:
            return False
        elif key == "at_bound":
            if isinstance(obj, VariableInfo):
                bound = obj.active_bound
            elif getattr(obj, "ctype", None) is pyo.Var:
                bound = active_bound(obj)
            else:
                continue
            if (bound is not None) != bool(value):
                return False
        elif key in ("prefix", "unit"):
            prefix = value if key == "prefix" else f"fs.{value}."
            if not obj.name.startswith(prefix):
                return False
        elif key in ("active", "fixed") and getattr(obj, key, None) != value:
            return False
    return True


def _residual_order(con):
    residual = equation_values(con)[3]
    return -abs(residual) if residual is not None else math.inf


def inspect_model(
    m,
    target="status",
    detail_level="summary",
    filters=None,
    limit=100,
    offset=0,
    origins=None,
    *,
    rev=0,
    state_seq=0,
    struct_hash="",
    mode="simulate",
    diagnostics=None,
):
    """Filter before slicing and render only the requested page.

    S0 has no EquationInfo.body or VariableInfo.dual fields. These additional
    values are keyed by component name in the projection's topology JSON.
    """
    projection = ModelProjection(
        rev=rev,
        state_seq=state_seq,
        struct_hash=struct_hash,
        mode=mode,
        dof=model_dof(m),
        diagnostics=diagnostics,
    )
    if target in ("status", "topology", "all"):
        projection.topology = _topology(m)
    types = {"variables": pyo.Var, "equations": pyo.Constraint, "streams": (Arc, Port)}
    if target == "constraints":
        target = "equations"
    if target not in (*types, "status", "topology", "all"):
        raise ValueError(f"Unknown inspection target {target!r}")
    dual = getattr(m, "dual", ComponentMap())
    total = 0
    filters = filters or {}
    incidence = None
    for key, ctype in types.items():
        if target not in (key, "all"):
            continue
        rows = (obj for obj in m.component_data_objects(ctype) if _matches(obj, filters))
        if key == "equations" and filters.get("sort") == "residual":
            rows = sorted(rows, key=_residual_order)
        for obj in rows:
            total += 1
            if total <= offset or (limit is not None and total > offset + limit):
                continue
            if key == "variables":
                if detail_level == "full" and incidence is None:
                    incidence = variable_incidence(m)
                projection.variables.append(_variable(obj, origins, incidence))
                if obj in dual:
                    projection.topology.setdefault("variable_duals", {})[obj.name] = (
                        _number(dual[obj])
                    )
            elif key == "equations":
                info, body = _equation(obj, origins, detail_level == "full", dual)
                projection.equations.append(info)
                projection.topology.setdefault("equation_bodies", {})[obj.name] = body
            else:
                projection.streams.append(_stream(obj))
    return InspectModelOutput(projection=projection, offset=offset, total=total)


def build_projection(m, *, previous=None, values_changed=True, **kwargs):
    """Capture all rows at the committed revision, without symbolic work by default."""
    if previous is not None and not values_changed:
        base = previous.model_copy(deep=True)
        vars_out = inspect_model(
            m,
            target="variables",
            limit=None,
            origins=kwargs.get("origins"),
            rev=kwargs.get("rev", base.rev),
            state_seq=kwargs.get("state_seq", base.state_seq),
            struct_hash=kwargs.get("struct_hash", base.struct_hash),
            mode=kwargs.get("mode", base.mode),
        ).projection
        base.rev = vars_out.rev
        base.state_seq = vars_out.state_seq
        base.struct_hash = vars_out.struct_hash
        base.mode = vars_out.mode
        base.dof = vars_out.dof
        base.variables = vars_out.variables
        base.topology["decision_targets"] = decision_targets(m)
        if "variable_duals" in vars_out.topology:
            base.topology["variable_duals"] = vars_out.topology["variable_duals"]
        if kwargs.get("diagnostics") is None:
            from .diagnostics import run_diagnostics

            residuals = {
                eq.name: eq.residual
                for eq in base.equations
                if eq.residual is not None
            }
            base.diagnostics = run_diagnostics(m, checks=["dm"], residuals=residuals)
        else:
            base.diagnostics = kwargs["diagnostics"]
        return base

    projection = inspect_model(m, target="all", limit=None, **kwargs).projection
    if projection.diagnostics is None:
        from .diagnostics import run_diagnostics

        residuals = {
            eq.name: eq.residual
            for eq in projection.equations
            if eq.residual is not None
        }
        projection.diagnostics = run_diagnostics(m, checks=["dm"], residuals=residuals)
    return projection


@dataclass(frozen=True)
class ProjectionCache:
    """Immutable serialized snapshot. A reader gets a detached S0 model each time."""

    payload: bytes

    @classmethod
    def capture(cls, m, **kwargs):
        return cls(build_projection(m, **kwargs).model_dump_json().encode())

    def read(self, *, stale_while_running=False):
        view = ModelProjection.model_validate_json(self.payload)
        view.stale_while_running = stale_while_running
        return view
