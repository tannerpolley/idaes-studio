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
"""Reconstruct the captured operating point and run on a disposable model."""

from math import isfinite
from time import monotonic
from typing import Literal

import pyomo.environ as pyo
from idaes.core import FlowsheetBlock
from idaes.core.util.model_statistics import degrees_of_freedom

from ..contracts.kernel_msgs import Contract, JsonObject, Revision
from ..kernel.builder import build_model
from ..kernel.checkpoint import restore_checkpoint, variables_in
from ..kernel.ipopt import ManagedIpopt
from ..workspace import (
    Hooks,
    code_fingerprint,
    compute_struct_hash,
    load_hooks,
    parse_units,
)
from ..workspace.schema import FlowsheetDocument, Optimization
from .contracts import Problem, Run, Seed
from .core import prepare, seed_values, simulate
from .verify import check_steady


class Request(Contract):
    action: Literal["seed", "run"]
    project_dir: str
    document: FlowsheetDocument
    rev: Revision
    state_seq: Revision
    struct_hash: str
    snapshot: str | None
    values: JsonObject | None
    live: JsonObject | None = None
    checkpoint: JsonObject | None
    run_id: str


def plant_document(doc):
    plant = doc.model_copy(deep=True)
    vessels = {v.unit for v in doc.dynamic.holdups}
    for name, unit in plant.units.items():
        unit.config["dynamic"] = name in vessels
        if name in vessels:
            unit.config["has_holdup"] = True
    plant.dynamic = None
    plant.specs = []
    plant.optimization = Optimization()
    return plant


def unit_names(data):
    if isinstance(data, dict):
        for k, v in data.items():
            if k == "units" and isinstance(v, str):
                yield v
            else:
                yield from unit_names(v)
    elif isinstance(data, list):
        for item in data:
            yield from unit_names(item)


def restore(m, doc, source, values, checkpoint, live):
    if (values is None) == (checkpoint is None) or (source["snapshot"] is None) != (
        checkpoint is None
    ):
        raise ValueError("Expected exactly one matching current or named seed")
    variables = {v.name: v for v in m.component_data_objects(pyo.Var)}
    flags = {
        key: (v.fixed, v.lb, v.ub, v.value if v.fixed else None)
        for key, v in variables.items()
    }
    active = {c.name for c in m.component_data_objects(pyo.Constraint, active=True)}
    if checkpoint is None:
        if live is None or live["variables"].keys() != variables.keys():
            raise ValueError("Missing or incompatible live seed variables")
        differences = []
        if live["dof"] != degrees_of_freedom(m):
            differences.append(f"live DOF {live['dof']} differs from rebuilt model")
        changed = active.symmetric_difference(live["active"])
        if changed:
            differences.append(f"active equations differ at {min(changed)}")
        for name, v in variables.items():
            if live["variables"][name] != [v.fixed, v.lb, v.ub]:
                differences.append(f"fixed flag or bounds differ at {name}")
                break
        if differences:
            raise ValueError(", ".join(differences))
    else:
        if (
            checkpoint["name"] != source["snapshot"]
            or checkpoint["struct_hash"] != source["struct_hash"]
            or checkpoint["specs"] != doc.model_dump(mode="json")["specs"]
        ):
            raise ValueError("Snapshot structure or ordered specifications differ")
        values = variables_in(checkpoint["state"])
        restore_checkpoint(m, checkpoint["state"])
        if active != {
            c.name for c in m.component_data_objects(pyo.Constraint, active=True)
        }:
            raise ValueError("Snapshot active equations differ")
    if variables.keys() != values.keys():
        raise ValueError(f"Seed variables differ: {variables.keys() ^ values.keys()}")
    for name, v in variables.items():
        saved = values[name]
        x = saved["value"]
        if (
            not isinstance(x, (int, float))
            or isinstance(x, bool)
            or not isfinite(x)
            or saved["units"] != str(v.get_units())
            or saved["index"] != repr(v.index())
            or (v.fixed, v.lb, v.ub, x if v.fixed else None) != flags[name]
            or (checkpoint is not None and v.value != x)
        ):
            raise ValueError(
                f"Incompatible seed value, index, units, fix or bounds at {name}"
            )
        if checkpoint is None:
            v.set_value(x)


def build(request, stage):
    doc = FlowsheetDocument.model_validate(request.document.model_dump())
    root = request.project_dir
    source = request.model_dump(include={"rev", "state_seq", "struct_hash", "snapshot"})
    if compute_struct_hash(doc, code_fingerprint(root)) != request.struct_hash:
        raise ValueError("Stale project structure or code fingerprint")
    hooks = load_hooks(root)
    if hooks != Hooks():
        raise ValueError("Project hooks or custom builder lack a dynamic equivalent")
    steady = build_model(doc, root, hooks=hooks)
    restore(steady, doc, source, request.values, request.checkpoint, request.live)
    relative = check_steady(steady)
    plan = doc.dynamic.model_dump()
    specs = doc.model_dump()["specs"]
    seed = Seed(
        **source,
        dof=0,
        units_ok=True,
        max_relative_residual=relative,
        values=seed_values(steady.fs, plan),
    )
    stage(seed)
    units = {key: parse_units(key) for key in set(unit_names([plan, specs]))}

    def shell():
        m = pyo.ConcreteModel()
        m.fs = FlowsheetBlock(
            dynamic=True,
            time_set=[plan["t_start"], plan["t_end"]],
            time_units=getattr(pyo.units, plan["time_units"]),
        )
        return m

    m = build_model(plant_document(doc), root, hooks=Hooks(build_model=shell))
    prepared = prepare(m, steady, plan, specs, units)
    if compute_struct_hash(doc, code_fingerprint(root)) != request.struct_hash:
        raise ValueError("Project changed during construction")
    return seed, m, steady, plan, prepared


def execute(request, emit, deadline):
    start = monotonic()
    record = request.model_dump(
        include={"rev", "state_seq", "struct_hash", "snapshot", "run_id"}
    )
    record.update(
        dynamic=request.document.dynamic,
        status="running",
        stage="seed",
        seed=None,
        time=[],
        series=[],
        metrics=[],
        checks=None,
        error=None,
    )

    def progress(stage, data):
        candidate = dict(record, **data, stage=stage, elapsed_s=monotonic() - start)
        if request.action == "run":
            # A nonfinite failed iterate must not displace the last usable prefix.
            event = Run.model_validate(candidate)
            emit({"run": event.model_dump(mode="json")})
        record.update(candidate)

    try:
        progress("seed", {})
        seed, m, steady, plan, prepared = build(
            request, lambda s: progress("build", dict(seed=s))
        )
        if request.action == "seed":
            emit({"seed": seed.model_dump(mode="json")})
            return
        result = simulate(m, steady, plan, prepared, ManagedIpopt(), progress, deadline)
        progress("finished", dict(result, status="converged"))
    except Exception as exc:
        code = (
            "VALIDATION_ERROR"
            if isinstance(exc, (ValueError, KeyError))
            and record["stage"] in ("seed", "build")
            else "BUILD_ERROR"
        )
        error = Problem(
            code=code,
            message=str(exc) or type(exc).__name__,
            details={"stage": record["stage"], **getattr(exc, "iterate_details", {})},
        )
        if request.action == "seed":
            emit({"error": error.model_dump()})
        else:
            progress(
                record["stage"],
                dict(
                    status="timeout" if isinstance(exc, TimeoutError) else "failed",
                    error=error,
                ),
            )
