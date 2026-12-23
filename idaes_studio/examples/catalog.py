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
"""Lightweight gallery inventory. Only workers execute recipe imports."""

from copy import deepcopy
from dataclasses import dataclass, field
from hashlib import sha256
from importlib import import_module
from importlib.util import find_spec
from pathlib import Path
import re


@dataclass(frozen=True)
class Recipe:
    id: str
    title: str
    description: str
    category: str
    ecosystem: str
    package: str
    build: str | None = None
    build_kwargs: dict = field(default_factory=dict)
    setup: tuple[str, ...] = ()
    initialize: str | None = None
    workspace: str | None = None
    verified: bool = False
    note: str = ""
    # Units of objective targets that the template's hooks.py leaves undeclared.
    objective_units: dict = field(default_factory=dict)
    solver_options: dict = field(default_factory=dict)


_RUNNERS = "idaes_studio.examples.runners:"
_DEMO = "idaes.models.flowsheets.demo_flowsheet:"
CORE = (
    Recipe(
        "hda_membrane",
        "Hydrodealkylation with membrane separation",
        "Convert toluene to benzene with hydrogen recycle.",
        "Chemical Processes",
        "IDAES",
        "idaes",
        workspace="hda_membrane",
        verified=True,
        objective_units={"ECON.profit_millions": "million USD/year"},
    ),
    Recipe(
        "btx_demo",
        "Benzene–toluene flash",
        "Mix, heat and separate a benzene and toluene feed.",
        "Chemical Processes",
        "IDAES",
        "idaes",
        build=_DEMO + "build_flowsheet",
        setup=(_DEMO + "set_scaling", _DEMO + "set_dof"),
        initialize=_DEMO + "initialize_flowsheet",
        verified=True,
    ),
    Recipe(
        "epcsaft_flash",
        "1-Propanol–benzene flash with ePC-SAFT",
        "Mix, heat and separate 1-propanol and benzene with the ePC-SAFT Engine.",
        "Chemical Processes",
        "IDAES",
        "epcsaft",
        workspace="epcsaft_flash",
        verified=True,
    ),
    Recipe(
        "supercritical_steam_cycle",
        "Supercritical steam cycle",
        "Expand steam through turbines and recover heat in feedwater heaters.",
        "Steam Power Generation",
        "IDAES",
        "idaes",
        build="idaes.models_extra.power_generation.flowsheets.supercritical_steam_cycle.supercritical_steam_cycle:main",
        initialize=_RUNNERS + "scale_inputs",
        verified=True,
    ),
    Recipe(
        "subcritical_boiler",
        "Subcritical boiler",
        "Circulate water through a steam drum, downcomer and furnace walls.",
        "Steam Power Generation",
        "IDAES",
        "idaes",
        build=_RUNNERS + "subcritical",
        initialize=_RUNNERS + "already_initialized",
        verified=True,
    ),
    Recipe(
        "scpc_full_plant",
        "Supercritical coal power plant",
        "Supply a steam turbine train with heat from a coal boiler.",
        "Steam Power Generation",
        "IDAES",
        "idaes",
        build=_RUNNERS + "full_plant",
        initialize=_RUNNERS + "scale_inputs",
        verified=True,
    ),
    Recipe(
        "supercritical_boiler",
        "Supercritical boiler",
        "Heat feedwater, generate steam and reheat turbine exhaust.",
        "Steam Power Generation",
        "IDAES",
        "idaes",
        build="idaes.models_extra.power_generation.flowsheets.supercritical_power_plant.boiler_subflowsheet_build:main",
        setup=(
            "idaes.models_extra.power_generation.flowsheets.supercritical_power_plant.boiler_subflowsheet_build:initialize",
            "idaes.models_extra.power_generation.flowsheets.supercritical_power_plant.boiler_subflowsheet_build:unfix_inlets",
        ),
        initialize=_RUNNERS + "scale_inputs",
        verified=True,
    ),
    Recipe(
        "bfb_methane_combustion",
        "Methane combustion in a bubbling bed",
        "React methane with iron oxide in a fluidized bed.",
        "Chemical Looping & Carbon Capture",
        "IDAES",
        "idaes",
        build="idaes.models_extra.gas_solid_contactors.flowsheets.ss_BFB_methane_combustion:main",
        initialize=_RUNNERS + "already_initialized",
        verified=True,
    ),
    Recipe(
        "mb_methane_combustion",
        "Methane combustion in a moving bed",
        "Contact methane with a descending iron oxide bed.",
        "Chemical Looping & Carbon Capture",
        "IDAES",
        "idaes",
        build="idaes.models_extra.gas_solid_contactors.flowsheets.ss_MB_methane_combustion:main",
        initialize=_RUNNERS + "already_initialized",
        verified=True,
    ),
    Recipe(
        "bfb_oc_oxidation",
        "Oxygen carrier regeneration",
        "Oxidize iron particles with air in a bubbling fluidized bed.",
        "Chemical Looping & Carbon Capture",
        "IDAES",
        "idaes",
        build="idaes.models_extra.gas_solid_contactors.flowsheets.ss_BFB_OC_oxidation:main",
        initialize=_RUNNERS + "already_initialized",
        verified=True,
    ),
)


def recipes():
    from .ecosystem import ECOSYSTEM

    return (*CORE, *ECOSYSTEM)


def _installed(package):
    if package == "epcsaft":
        from idaes_studio.databank.epcsaft_store import capability

        return capability().usable
    return find_spec(package) is not None


def available():
    return [r for r in recipes() if r.verified and _installed(r.package)]


def _resolve(ref):
    module, name = ref.split(":")
    return getattr(import_module(module), name)


def run_recipe(id, step, m=None):
    recipe = next(r for r in recipes() if r.id == id)
    if step == "build":
        from pyomo.environ import ConcreteModel

        result = _resolve(recipe.build)(**recipe.build_kwargs)
        if isinstance(result, tuple):
            result = next(item for item in result if isinstance(item, ConcreteModel))
        if result.fs.config.dynamic:
            raise ValueError("Studio requires a steady-state example")
        for ref in recipe.setup:
            _resolve(ref)(result)
        return result
    if step == "initialize":
        return _resolve(recipe.initialize)(m)
    raise ValueError(step)


def stage(recipe, target_dir):
    from idaes_studio.workspace import (
        FlowsheetDocument,
        init_project,
        save_flowsheet_atomic,
    )
    from .cache import read_canvas

    target = Path(target_dir)
    if recipe.workspace:
        doc = init_project(target, template=recipe.workspace)
    else:
        target.mkdir(parents=True, exist_ok=True)
        options = deepcopy(recipe.solver_options)
        doc = FlowsheetDocument(
            name=recipe.id,
            description=recipe.description,
            solver={"options": options} if options else {},
        )
        code = (
            "from idaes_studio.examples.catalog import run_recipe\n\n"
            f"def build_model():\n    return run_recipe({recipe.id!r}, 'build')\n"
        )
        if recipe.initialize:
            code += f"\ndef custom_init(m):\n    run_recipe({recipe.id!r}, 'initialize', m)\n"
        (target / "hooks.py").write_text(code, encoding="utf-8")
    canvas = read_canvas(recipe.id)
    if canvas is not None:
        # The cache holds the user's layout. Only the template declares transfers.
        canvas = {k: v for k, v in canvas.items() if k != "transfers"}
        if "transfers" in doc.canvas:
            canvas["transfers"] = deepcopy(doc.canvas["transfers"])
        doc = doc.model_copy(update={"canvas": canvas})
    save_flowsheet_atomic(target, doc)
    return doc


def _shipped_recipes(project_dir):
    """Recipes whose template hooks.py this project uses unchanged.

    Compares bytes only. Project code is never imported or executed.
    """
    from idaes_studio.workspace.project import project_path

    try:
        hooks = project_path(project_dir, "hooks.py")
        if not hooks.is_file():
            return
        digest = sha256(hooks.read_bytes()).digest()
    except (OSError, ValueError):
        return
    for recipe in recipes():
        if not recipe.workspace:
            continue
        shipped = _template(recipe) / "hooks.py"
        if shipped.is_file() and sha256(shipped.read_bytes()).digest() == digest:
            yield recipe


def _template(recipe):
    return Path(__file__).resolve().parent / recipe.workspace


def shipped_transfers(project_dir):
    """Transfers of the template whose hooks.py this project uses unchanged."""
    from idaes_studio.workspace import load_flowsheet

    for recipe in _shipped_recipes(project_dir):
        source = _template(recipe) / "flowsheet.yaml"
        if source.is_file():
            if transfers := load_flowsheet(source).canvas.get("transfers"):
                return transfers
    return []


def shipped_objective_units(project_dir):
    """Objective units of the template whose hooks.py this project uses unchanged."""
    for recipe in _shipped_recipes(project_dir):
        if recipe.objective_units:
            return recipe.objective_units
    return {}


def label_objective(document, topology, shipped):
    """Add the shipped unit to Studio's objective where Pyomo declares none."""
    objective, units = document.optimization.objective, topology.get("kpi_units", {})
    if objective and objective.target and units.get("objective", "") is None:
        units["objective"] = shipped.get(objective.target.removeprefix("fs."))


def _endpoint(path):
    parts = path.split(".")
    if parts[0] == "fs" and len(parts) > 2:
        parts = parts[1:]
    return parts[0], ".".join(parts[1:])


def display_canvas(document, topology, transfers):
    """Canvas to draw, with template transfers a project saved before they existed.

    The document is never changed, so the addition cannot reach the project files.
    """
    if "transfers" in document.canvas or not transfers:
        return document.canvas
    units = topology.get("units", {})
    arcs = [(a.source, a.destination) for a in document.arcs.values()]
    arcs += [(a["source"], a["destination"]) for a in topology.get("arcs", {}).values()]
    connected = {_endpoint(path) for arc in arcs for path in arc}

    def free(path, inlet):
        unit, port = _endpoint(path)
        # Topology lists port names only. The canvas tells their direction this way.
        return (
            port in units.get(unit, {}).get("ports", ())
            and bool(re.search(r"inlet|feed|in\d*$", port, re.IGNORECASE)) == inlet
            and (unit, port) not in connected
        )

    applicable = [
        t
        for t in transfers
        if free(t["source"], False) and free(t["destination"], True)
    ]
    if not applicable:
        return document.canvas
    return {**document.canvas, "transfers": deepcopy(applicable)}
