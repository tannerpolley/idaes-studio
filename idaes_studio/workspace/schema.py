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
"""Versioned flowsheet documents. Block names are keys, specs run in list order."""

from graphlib import CycleError, TopologicalSorter
import hashlib
import json
import keyword
from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import Field, field_validator, model_validator

from ..costing.schema import CostingSpec
from ..dynamics.contracts import DynamicSpec
from ..contracts.kernel_msgs import Contract, JsonObject
from ..distillation.contracts import validate_columns
from ..contracts.ops import (
    AddInequalityOp,
    Mode,
    Name,
    ScaleSpecOp,
    SetBoundsOp,
    SetObjectiveOp,
    SetSpecOp,
    UnfixSpecOp,
)


def _flat_options(entries):
    return {
        key: value
        for key, value in entries.items()
        if key not in ("name", "options") and not isinstance(value, dict)
    }


def solver_options(solver: dict) -> dict:
    """Effective IPOPT options: flat entries overlaid by the nested ``options``."""
    return _flat_options({**solver, **(solver.get("options") or {})})


def edit_solver_config(solver: dict, config: dict) -> dict:
    """Return the solver settings after an ``update_solver_config`` edit."""
    old, new = solver.get("options"), config.get("options")
    if "options" not in config and old is None:
        return {**solver, **config}
    flat = _flat_options(config)
    options = {**flat, **(new or {})} if "options" in config else {**old, **flat}
    # An empty nested edit clears the flat options too. Otherwise drop only the
    # flat entries that a nested value hides, so they cannot return later.
    cleared = "options" in config and not new
    hidden = _flat_options(solver if cleared else {**(old or {}), **options})
    kept = {k: v for k, v in solver.items() if k not in hidden}
    settings = {k: v for k, v in config.items() if k not in flat}
    return {**kept, **settings, "options": options}


class Block(Contract):
    type_id: Name
    config: JsonObject = {}


class Arc(Contract):
    source: Name
    destination: Name


Spec = Annotated[
    SetSpecOp | UnfixSpecOp | SetBoundsOp | ScaleSpecOp, Field(discriminator="op")
]


class Objective(SetObjectiveOp):
    op: Literal["set_objective"] = "set_objective"
    target: Name | None = None


class Inequality(AddInequalityOp):
    op: Literal["add_inequality"] = "add_inequality"


class Optimization(Contract):
    objective: Objective | None = None
    decisions: list[Name] = []
    inequalities: list[Inequality] = []
    studies: list[JsonObject] = []


class FlowsheetDocument(Contract):
    version: Literal[1] = 1
    name: Name = "Untitled"
    description: str = ""
    mode: Mode = "simulate"
    property_packages: dict[Name, Block] = {}
    reaction_packages: dict[Name, Block] = {}
    units: dict[Name, Block] = {}
    arcs: dict[Name, Arc] = {}
    specs: list[Spec] = []
    optimization: Optimization = Optimization()
    solver: JsonObject = {}
    initialization: JsonObject = {}
    canvas: JsonObject = {}
    costing: CostingSpec | None = None
    dynamic: DynamicSpec | None = Field(
        default=None, exclude_if=lambda value: value is None
    )

    @field_validator("specs", mode="before")
    @classmethod
    def default_spec_operation(cls, specs):
        if isinstance(specs, list):
            return [
                {"op": "set_spec", **s} if isinstance(s, dict) else s for s in specs
            ]
        return specs

    @model_validator(mode="after")
    def check_names(self):
        names = [
            *self.property_packages,
            *self.reaction_packages,
            *self.units,
            *self.arcs,
            *(item.name for item in self.optimization.inequalities),
        ]
        if self.dynamic is not None:
            self.dynamic.check_document(self.mode, self.units)
            names.extend(c.id for c in self.dynamic.controllers)
        if len(set(names)) != len(names):
            raise ValueError("Flowsheet component names must be unique")
        for name in names:
            if (
                not name.isidentifier()
                or not name.isascii()
                or name.startswith("_")
                or keyword.iskeyword(name)
            ):
                raise ValueError(f"Invalid component name {name!r}")
        validate_columns(self)
        return self


def is_acyclic(edges) -> bool:
    """Tell whether every unit can follow the units that feed it."""
    upstream = {}
    for source, destination in edges:
        upstream.setdefault(destination, set()).add(source)
    try:
        TopologicalSorter(upstream).prepare()
    except CycleError:
        return False
    return True


def load_flowsheet(source: Path | str) -> FlowsheetDocument:
    """Load YAML text or a Path to a document or project directory."""
    if isinstance(source, Path):
        if source.is_dir():
            source /= "flowsheet.yaml"
        source = source.read_text(encoding="utf-8")
    return FlowsheetDocument.model_validate(yaml.safe_load(source))


def dump_flowsheet(doc: FlowsheetDocument) -> str:
    """Use field order and preserve declaration order within each section."""
    return yaml.safe_dump(
        doc.model_dump(mode="json"), sort_keys=False, allow_unicode=True
    )


def compute_struct_hash(doc: FlowsheetDocument, hooks_signature: str = "") -> str:
    """Hash construction inputs, excluding run settings, specs and presentation."""
    data = doc.model_dump(
        mode="json",
        include={"version", "property_packages", "reaction_packages", "units", "arcs"},
    )
    data["hooks_signature"] = hooks_signature
    encoded = json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode()).hexdigest()
