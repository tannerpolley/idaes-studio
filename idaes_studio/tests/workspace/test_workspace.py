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
"""Workspace boundary tests, including a standalone Peng-Robinson heater."""

import ast
import os
from pathlib import Path
import re
import subprocess
import sys

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("yaml")
pytest.importorskip("pydantic", minversion="2")

import pyomo.environ as pyo
from idaes.core import FlowsheetBlock
from idaes.models.properties.modular_properties import (
    GenericParameterBlock,
    GenericReactionParameterBlock,
)
from idaes.models.properties.modular_properties.eos.ceos import cubic_roots_available
from idaes.models.properties.modular_properties.examples import BT_PR
from idaes_studio.workspace.schema import edit_solver_config, solver_options
from idaes_studio.workspace import (
    FlowsheetDocument,
    WorkspaceSecurityError,
    code_fingerprint,
    compute_struct_hash,
    dump_flowsheet,
    export_python,
    generate_python,
    init_project,
    list_project_files,
    load_flowsheet,
    load_hooks,
    parse_units,
    resolve_config,
    resolve_ref,
    save_flowsheet_atomic,
)

MODULAR = "idaes.models.properties.modular_properties"
CONFIG = {
    "$ref": f"{MODULAR}.examples.BT_PR:configuration",
    "$override": {
        "pressure_ref": {"$q": [100, "kPa"]},
        "base_units": {"temperature": {"$units": "K"}},
    },
}


@pytest.mark.component
def test_resolve_generic_package():
    model = pyo.ConcreteModel()
    model.fs = FlowsheetBlock(dynamic=False)
    config = resolve_config(CONFIG)
    model.fs.props = GenericParameterBlock(**config)
    assert set(model.fs.props.component_list) == {"benzene", "toluene"}
    assert pyo.value(model.fs.props.pressure_ref) == pytest.approx(100000)
    assert config["base_units"]["mass"] is pyo.units.kg
    assert config["base_units"]["temperature"] is pyo.units.K
    assert BT_PR.configuration["pressure_ref"][0] == 101325
    assert (
        config["components"]["benzene"]
        is not BT_PR.configuration["components"]["benzene"]
    )


@pytest.mark.component
def test_reaction_package_with_local_binding():
    prefix = f"{MODULAR}.examples.reactions.reaction_example."
    m = pyo.ConcreteModel()
    m.pp = GenericParameterBlock(
        **resolve_config({"$ref": prefix + "thermo_configuration"})
    )
    config = resolve_config(
        {
            "$ref": prefix + "rxn_configuration",
            "$override": {"property_package": {"$ref": "pp"}},
        },
        bindings={"pp": m.pp},
    )
    m.rp = GenericReactionParameterBlock(**config)
    assert m.rp.config.property_package is m.pp
    assert set(m.rp.rate_reaction_idx) == {"R1"}


@pytest.mark.unit
@pytest.mark.parametrize(
    "ref",
    [
        "os.system",
        "subprocess.Popen",
        "builtins.eval",
        "sys.exit",
        "pp",
        "custom...module:obj",
        "idaes.core:Component.__class__",
        "idaes.:foo",
        "pyomo.environx:Var",
        "custom.foo:bar()",
        "custom.foo:__builtins__",
        "idaes_studio.cli:main",
        "idaes.core:foo;print(1)",
    ],
)
def test_reject_reference(ref):
    with pytest.raises(WorkspaceSecurityError, match="Disallowed"):
        resolve_config({"nested": [{"$ref": ref}]})
    doc = FlowsheetDocument(units={"H": {"type_id": ref}})
    with pytest.raises(WorkspaceSecurityError):
        generate_python(doc)


@pytest.mark.unit
@pytest.mark.parametrize(
    "source",
    [
        "__import__('os')",
        "1+1",
        "foo()",
        "K.__class__",
        "K[0]",
        "K**True",
        "K**100000",
        "K**(2+1)",
        "K // s",
        "convert",
        "K or s",
        "K # comment",
    ],
)
def test_reject_units(source):
    with pytest.raises(ValueError, match="unit"):
        resolve_config({"$q": [2, source]})


@pytest.mark.unit
@pytest.mark.parametrize(
    "bad",
    [
        {"$override": {}},
        {"$ref": "pyomo.environ:Var", "typo": 1},
        {"$q": ["not a number", "K"]},
        {"$units": "K", "$q": [5, "mol"]},
        {"$ref": "pyomo.environ:Var", "$override": {"foo": 2}},
    ],
)
def test_reject_malformed_directives(bad):
    with pytest.raises(ValueError):
        resolve_config(bad)


@pytest.mark.unit
def test_compound_units():
    u = pyo.units
    for expression, expected in (
        ("mol/(m**2*s*Pa)", u.mol / (u.m**2 * u.s * u.Pa)),
        ("J/mol/K", u.J / (u.mol * u.K)),
        ("W", u.J / u.s),
        ("mol*s**-1", u.mol / u.s),
        ("bar", u.bar),
    ):
        assert (
            u.convert_value(1, from_units=parse_units(expression), to_units=expected)
            == 1
        )
    assert resolve_ref("pyomo.environ:Var") is pyo.Var


@pytest.fixture
def heater():
    return FlowsheetDocument(
        name="BT heater",
        property_packages={
            "props": {
                "type_id": MODULAR + ":GenericParameterBlock",
                "config": CONFIG,
            }
        },
        units={
            "H": {
                "type_id": "idaes.models.unit_models:Heater",
                "config": {"property_package": {"$ref": "props"}},
            }
        },
        specs=[
            {"target": "H.inlet.flow_mol[0]", "value": 5, "units": "mol/s"},
            {"target": "H.inlet.temperature[0]", "value": 365, "units": "K"},
            {"target": "H.inlet.pressure[0]", "value": 101.325, "units": "kPa"},
            {"target": "H.inlet.mole_frac_comp[0,benzene]", "value": 0.5},
            {"target": "H.inlet.mole_frac_comp[0,toluene]", "value": 0.5},
            {"target": "H.heat_duty[0]", "value": 0},
            {"op": "unfix_spec", "target": "H.heat_duty[0]"},
            {"target": "H.heat_duty[0]", "value": -5000, "units": "W"},
            {
                "op": "set_bounds",
                "target": "H.heat_duty[0]",
                "lb": -10,
                "ub": None,
                "units": "kW",
            },
        ],
        optimization={
            "objective": {"target": "H.heat_duty[0]", "sense": "maximize"},
            "decisions": ["H.heat_duty[0]"],
            "inequalities": [
                {
                    "name": "limit",
                    "target": "H.heat_duty[0]",
                    "sense": "<=",
                    "value": 0,
                    "units": "W",
                }
            ],
        },
        solver={"options": {"tol": 1e-8}},
    )


MIXED = {
    "name": "ipopt",
    "writer_config": {"linear_presolve": False},
    "tol": 1e-6,
    "bound_relax_factor": 0,
    "options": {"tol": 1e-7, "max_iter": 50},
}


@pytest.mark.unit
@pytest.mark.parametrize(
    "solver, expected",
    [
        ({}, {}),
        ({"options": {}}, {}),
        ({"options": None, "tol": 1e-6}, {"tol": 1e-6}),
        ({"name": "ipopt", "writer_config": {}, "tol": 1e-6}, {"tol": 1e-6}),
        ({"options": {"bound_relax_factor": 0}}, {"bound_relax_factor": 0}),
        (MIXED, {"tol": 1e-7, "max_iter": 50, "bound_relax_factor": 0}),
    ],
)
def test_solver_options(solver, expected):
    assert solver_options(solver) == expected
    source = generate_python(FlowsheetDocument(solver=solver))
    exported = re.search(r"solver_options\.update\((.*)\)", source).group(1)
    assert ast.literal_eval(exported) == expected


@pytest.mark.unit
@pytest.mark.parametrize(
    "solver, edits, saved",
    [
        # Without nested options a flat edit stays flat.
        ({"tol": 1}, [{"tol": 2, "max_iter": 3}], {"tol": 2, "max_iter": 3}),
        # Both edit orders.
        ({}, [{"options": {"tol": 1}}, {"tol": 2}], {"options": {"tol": 2}}),
        ({}, [{"tol": 2}, {"options": {"tol": 1}}], {"options": {"tol": 1}}),
        (
            {"options": {}},
            [{"tol": 1}, {"max_iter": 5}, {"tol": 2}],
            {"options": {"tol": 2, "max_iter": 5}},
        ),
        # A nested edit replaces the nested object and keeps other flat settings.
        (
            {"mu_init": 9, "options": {"tol": 1}},
            [{"options": {"max_iter": 5}}],
            {"mu_init": 9, "options": {"max_iter": 5}},
        ),
        # A flat value the nested one hid must not return.
        (
            {"tol": 8, "options": {"tol": 1}},
            [{"options": {"max_iter": 5}}],
            {"options": {"max_iter": 5}},
        ),
        (
            {"tol": 8, "options": {"tol": 1}},
            [{"max_iter": 5}],
            {"options": {"tol": 1, "max_iter": 5}},
        ),
        # Nested wins inside one edit.
        (
            {"options": {"mu_init": 9}},
            [{"tol": 2, "max_iter": 5, "options": {"tol": 1}}],
            {"options": {"tol": 1, "max_iter": 5}},
        ),
        # Clearing removes every option but no other setting.
        (
            MIXED,
            [{"options": {}}],
            {k: MIXED[k] for k in ("name", "writer_config")} | {"options": {}},
        ),
        # Settings that are not options stay outside them.
        (
            {"options": {"tol": 1}},
            [{"name": "ipopt", "writer_config": {}}],
            {"name": "ipopt", "writer_config": {}, "options": {"tol": 1}},
        ),
    ],
)
def test_edit_solver_config(solver, edits, saved):
    for edit in edits:
        solver = edit_solver_config(solver, edit)
    assert solver == saved


@pytest.mark.unit
def test_fixed_point_and_hash(heater):
    text = dump_flowsheet(heater)
    doc = load_flowsheet(text)
    assert dump_flowsheet(doc) == text
    assert doc == heater
    original = compute_struct_hash(doc)
    doc.canvas["H"] = {"x": 40, "y": 20}
    doc.specs[0].value = 6
    assert compute_struct_hash(doc) == original
    assert compute_struct_hash(doc, hooks_signature="changed") != original
    doc.units["H"].config["has_pressure_change"] = True
    assert compute_struct_hash(doc) != original


@pytest.mark.unit
@pytest.mark.parametrize("function", ["fsync", "replace"])
def test_atomic_fault(tmp_path, monkeypatch, function, heater):
    init_project(tmp_path, name="Previous")
    old = (tmp_path / "flowsheet.yaml").read_bytes()

    def fault(*args):
        raise OSError("injected fault")

    monkeypatch.setattr(os, function, fault)
    with pytest.raises(OSError, match="injected fault"):
        save_flowsheet_atomic(tmp_path, heater)
    assert (tmp_path / "flowsheet.yaml").read_bytes() == old
    assert list_project_files(tmp_path) == ["flowsheet.yaml"]


@pytest.mark.unit
def test_project_ownership(tmp_path):
    root = tmp_path / "project"
    init_project(root)
    hooks = root / "hooks.py"
    hooks.write_text("def post_build(m): m.flag = 1\n")
    custom = root / "custom" / "user.py"
    custom.write_text("config = {'user': 1}\n")
    before = code_fingerprint(root)
    with pytest.raises(FileExistsError):
        init_project(root)
    init_project(root, name="New", force=True)
    assert load_flowsheet(root).name == "New"
    assert before == code_fingerprint(root)
    assert (root / "snapshots").is_dir()
    (root / ".idaes-studio" / "token").write_text("private")
    (root / "escape").symlink_to(tmp_path, target_is_directory=True)
    (root / "alias.py").symlink_to(hooks)
    assert list_project_files(root) == ["custom/user.py", "flowsheet.yaml", "hooks.py"]
    for path in [
        "hooks.py",
        "custom/user.py",
        "../export.py",
        "escape/a.py",
        "alias.py",
        ".idaes-studio/token",
        "flowsheet.yaml",
    ]:
        with pytest.raises(ValueError):
            export_python(root, path)
    assert before == code_fingerprint(root)


@pytest.mark.unit
def test_hooks_and_custom_code(tmp_path, monkeypatch):
    for name in ("custom", "custom.user", "hooks"):
        monkeypatch.setitem(sys.modules, name, None)
        del sys.modules[name]
    for n in range(2):
        root = tmp_path / str(n)
        init_project(root)
        assert load_hooks(root).post_build is None
        before = code_fingerprint(root)
        (root / "custom" / "user.py").write_text(f"config = {{'key': {n}}}\n")
        after = code_fingerprint(root)
        assert after != before
        hooks = root / "hooks.py"
        hooks.write_text(
            "from custom.user import config\ndef post_build(m): m.n = config['key']\n"
        )
        assert code_fingerprint(root) != after
        m = pyo.ConcreteModel()
        load_hooks(root).post_build(m)
        assert m.n == n
        assert resolve_config({"$ref": "custom.user:config"}, root) == {"key": n}
        hooks.write_text("def custom_init(m, other): pass\n")
        with pytest.raises(ValueError, match="custom_init"):
            load_hooks(root)


@pytest.mark.component
@pytest.mark.solver
@pytest.mark.skipif(
    not cubic_roots_available() or not pyo.SolverFactory("ipopt").available(False),
    reason="Requires cubic roots and IPOPT",
)
def test_standalone_heater(tmp_path, heater):
    init_project(tmp_path)
    save_flowsheet_atomic(tmp_path, heater)
    out = export_python(tmp_path)
    path = Path(out.path)
    assert path.read_text() == generate_python(heater)
    assert "idaes_studio" not in path.read_text()
    run = subprocess.run(
        [
            sys.executable,
            "-c",
            """
import runpy, sys
model = runpy.run_path(sys.argv[1], run_name="__main__")["m"]
assert "idaes_studio" not in sys.modules
heater = model.fs.H
assert heater.heat_duty[0].lb == -10000
assert abs(heater.outlet.temperature[0].value - 358.6) < 0.1
assert abs(heater.outlet.pressure[0].value - 101325) < 1e-6
""",
            str(path),
        ],
        text=True,
        capture_output=True,
        timeout=90,
    )
    assert run.returncode == 0, run.stdout + run.stderr
    assert "IPOPT:" in run.stdout


@pytest.mark.component
@pytest.mark.solver
@pytest.mark.skipif(
    not pyo.SolverFactory("ipopt").available(False), reason="Requires IPOPT"
)
def test_custom_arc_optimization_and_verification(tmp_path):
    init_project(tmp_path)
    (tmp_path / "custom" / "stream.py").write_text("""
import pyomo.environ as pyo
from pyomo.network import Port
from idaes.core import declare_process_block_class, UnitModelBlockData

@declare_process_block_class("Stream")
class StreamData(UnitModelBlockData):
    def build(self):
        super().build()
        self.flow = pyo.Var(bounds=(0, 10))
        self.port = Port()
        self.port.add(self.flow, "flow")
""")
    (tmp_path / "hooks.py").write_text("""
import pyomo.environ as pyo

def post_build(m):
    assert m.fs.transfer.expanded_block is not None
    m.fs.cost = pyo.Expression(expr=(m.fs.sink.flow - 5)**2)

def custom_constraints(m):
    m.fs.minimum = pyo.Constraint(expr=m.fs.source.flow >= 1)

def custom_init(m):
    assert m.fs.source.flow.fixed
    m.fs.sink.flow.set_value(m.fs.source.flow.value)

def custom_scaling(m):
    assert m.fs.sink.flow.value == 2

def objective(m):
    return m.fs.cost
""")
    doc = FlowsheetDocument(
        units={
            name: {"type_id": "custom.stream:Stream"} for name in ("source", "sink")
        },
        arcs={"transfer": {"source": "source.port", "destination": "sink.port"}},
        mode="optimize",
        specs=[{"target": "source.flow", "value": 2}],
        optimization={
            "decisions": ["source.flow"],
            "inequalities": [
                {"name": "capacity", "target": "sink.flow", "sense": "<=", "value": 4}
            ],
        },
        solver={"options": {"tol": 1e-10, "bound_relax_factor": 0}},
    )
    save_flowsheet_atomic(tmp_path, doc)
    result = export_python(
        tmp_path,
        path="out/run.py",
        verify=True,
        reference_values={"source.flow": 4, "sink.flow": 4, "cost": 1},
    )
    assert result.verified
    assert result.max_relative_error < 1e-8
    mismatch = export_python(tmp_path, verify=True, reference_values={"sink.flow": 5})
    assert mismatch.verified is False
    assert mismatch.max_relative_error == pytest.approx(0.2)
    assert Path(mismatch.path).is_file()


@pytest.mark.unit
def test_reject_imported_module_alias():
    with pytest.raises(ValueError, match="Disallowed"):
        resolve_ref("idaes.config:os.system")


@pytest.mark.unit
def test_example_copy_preserves_existing_code(tmp_path, monkeypatch):
    from idaes_studio.workspace import project

    example = tmp_path / "examples" / "hda_membrane"
    (example / "custom").mkdir(parents=True)
    (example / "custom" / "membrane.py").write_text("area = 3\n")
    (example / "hooks.py").write_text("def custom_init(m): pass\n")
    (example / "flowsheet.yaml").write_text("name: HDA\n")
    monkeypatch.setattr(project, "__file__", str(tmp_path / "workspace" / "project.py"))
    root = tmp_path / "new"
    doc = init_project(root, template="hda_membrane")
    assert doc.name == "HDA"
    assert (root / "custom" / "membrane.py").read_text() == "area = 3\n"
    assert (root / "hooks.py").read_text() == "def custom_init(m): pass\n"
    (root / "hooks.py").write_text("# my hooks")
    init_project(root, template="hda_membrane", force=True)
    assert (root / "hooks.py").read_text() == "# my hooks"
