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
"""Wire-format regression tests independent of the Studio server."""

import json
from pathlib import Path
import socket
import subprocess
import sys
from types import SimpleNamespace

from click.testing import CliRunner
import pytest

pytest.importorskip("pydantic", minversion="2")
from pydantic import TypeAdapter, ValidationError

import idaes_studio as studio
from idaes_studio.cli import main
from idaes_studio.contracts import (
    ExampleSummary,
    ExamplesListOutput,
    LoadExampleInput,
    LoadExampleOutput,
    BuildRequest,
    ChatEvent,
    FlowsheetOp,
    KernelMessage,
    PatchRequest,
    PlanRequest,
    PlanResponse,
    StudioManifest,
    TOOL_MODELS,
    WsEvent,
    export_schema,
    tool_input_schema,
)
from idaes_studio.contracts.kernel_msgs import (
    Contract,
    MAX_FRAME_BYTES,
    encode_frame,
    read_frame,
)


@pytest.mark.unit
def test_lazy_import():
    script = """
import sys
import idaes_studio
loaded = {"fastapi", "uvicorn", "fastmcp", "mcp"}.intersection(sys.modules)
assert not loaded, loaded
"""
    subprocess.run([sys.executable, "-c", script], check=True)


@pytest.mark.unit
def test_missing_idaes(monkeypatch):
    monkeypatch.setitem(sys.modules, "idaes", None)
    result = CliRunner().invoke(main, ["serve", "--no-open"])
    assert result.exit_code == 1
    assert "pip install 'idaes-studio[idaes]'" in result.output


LAZY_COMMANDS = {"serve", "init", "connect", "mcp-stdio", "export", "token"}
COMMANDS = LAZY_COMMANDS | {"import-dwsim"}


@pytest.mark.unit
def test_help():
    runner = CliRunner()
    result = runner.invoke(main, ["--help"])
    assert result.exit_code == 0, result.output
    assert {
        line.split()[0]
        for line in result.output.split("Commands:")[1].splitlines()
        if line.strip()
    } == COMMANDS
    for command in COMMANDS:
        assert runner.invoke(main, [command, "--help"]).exit_code == 0


@pytest.mark.unit
@pytest.mark.parametrize("command", sorted(LAZY_COMMANDS))
def test_missing_component(monkeypatch, command):
    def missing(name):
        raise ModuleNotFoundError(name=name)

    monkeypatch.setattr(studio, "import_module", missing)
    result = CliRunner().invoke(main, [command])
    assert result.exit_code == 1
    assert "Error: idaes_studio." in result.output
    assert "not implemented yet" in result.output


@pytest.mark.unit
def test_serve_options(monkeypatch, studio_project_dir):
    calls = []
    server = SimpleNamespace(serve=lambda **kwargs: calls.append(kwargs))
    monkeypatch.setattr(studio, "import_module", lambda name: server)
    runner = CliRunner()
    assert runner.invoke(main, ["serve"]).exit_code == 0
    assert calls == [
        dict(
            project_dir=Path("."),
            host="127.0.0.1",
            port=8000,
            allow_exec=False,
            open_browser=True,
        )
    ]
    result = runner.invoke(
        main,
        [
            "serve",
            "--project",
            str(studio_project_dir),
            "--allow-exec",
            "--no-open",
            "--port",
            "9123",
        ],
    )
    assert result.exit_code == 0, result.output
    assert calls[-1] == dict(
        project_dir=studio_project_dir,
        host="127.0.0.1",
        port=9123,
        allow_exec=True,
        open_browser=False,
    )
    assert runner.invoke(main, ["serve", "--host", "0.0.0.0"]).exit_code == 2
    with pytest.raises(ValueError, match="127.0.0.1"):
        studio.launch(".", host="0.0.0.0")
    assert len(calls) == 2


@pytest.mark.unit
def test_static_ignore(studio_dir):
    assert (studio_dir / "static" / ".gitignore").read_bytes() == b"*\n!.gitignore\n"


OPS = [
    {"op": "add_property_package", "name": "pp", "type_id": "custom.props:PP"},
    {"op": "update_property_package", "name": "pp", "config": {"phase": "Vap"}},
    {"op": "remove_property_package", "name": "pp"},
    {"op": "add_reaction_package", "name": "rp", "type_id": "custom.rxn:RP"},
    {"op": "update_reaction_package", "name": "rp", "config": {"pp": {"$ref": "pp"}}},
    {"op": "remove_reaction_package", "name": "rp"},
    {"op": "add_unit", "name": "U", "type_id": "custom.unit:Unit"},
    {"op": "update_unit", "name": "U", "config": {"dynamic": False}},
    {"op": "remove_unit", "name": "U"},
    {"op": "add_arc", "name": "a", "source": "U.outlet", "destination": "V.inlet"},
    {"op": "remove_arc", "name": "a"},
    {"op": "set_spec", "target": "U.T", "value": 325, "units": "K"},
    {"op": "unfix_spec", "target": "U.T"},
    {"op": "set_bounds", "target": "U.T", "lb": 290, "ub": None},
    {"op": "scale_spec", "target": "U.T", "factor": 0.01},
    {"op": "remove_spec", "target": "U.T"},
    {"op": "set_objective", "target": "profit", "sense": "maximize"},
    {"op": "add_decision", "target": "U.T"},
    {"op": "remove_decision", "target": "U.T"},
    {
        "op": "add_inequality",
        "name": "limit",
        "target": "U.T",
        "sense": "<=",
        "value": 450,
    },
    {"op": "remove_inequality", "name": "limit"},
    {"op": "set_mode", "mode": "optimize"},
    {"op": "update_canvas_layout", "layout": {"U": {"x": 10, "y": 20}}},
    {"op": "update_solver_config", "config": {"tol": 1e-8}},
    {"op": "update_init_config", "config": {"strategy": "hook"}},
]
TIME = "2026-01-01T00:00:00Z"
STATE = dict(rev=1, state_seq=2, struct_hash="h")
ERROR = dict(code="SOLVE_FAILED", message="failed", details={"residual": 1.5})
ROW = dict(iter=0, obj=1.2, inf_pr=0.1, inf_du=1e-2, restoration=True)
REPORT = dict(
    dof=0,
    dm=dict(
        underconstrained=[dict(variables=["U.T"])],
        overconstrained=[dict(equations=["V.e"])],
    ),
    unit_overlays={"U": dict(uc=["U.T"])},
    arc_overlays={"a": dict(oc=["V.e"])},
    warnings=[dict(code="bound", message="at bound")],
    known_benign=[dict(code="dew", message="unused", reason="vapor only")],
    unsupported=[dict(name="b", type_id="m:GreyBox", reason="external")],
    svd=dict(singular_values=[0.1, 0.01]),
    degeneracy_sets=[dict(equations=["V.e", "V.e2"])],
    jacobian=dict(condition_number=10, scaled=True),
    scaling=dict(large_residuals=[dict(name="V.e", value=1.0)]),
    property_checks=[
        dict(
            state="V.s[0]",
            quantity="Vapor fraction",
            value=0.1,
            reference=None,
            units="dimensionless",
            status="undecided",
            message="unresolved",
        )
    ],
)
EVENTS = [
    dict(type="model_state_updated", dof=1),
    dict(type="topology_changed", struct_hash="h"),
    dict(type="solve_started", job_id="j", mode="simulate"),
    dict(type="solve_iteration", job_id="j", iterations=[ROW]),
    dict(type="solve_stage_changed", job_id="j", stage="precheck"),
    dict(type="solve_finished", job_id="j", status="failed", error=ERROR),
    dict(type="diagnostics_updated", report=REPORT),
    dict(type="workspace_reloaded", generation=2),
    dict(type="activity_logged", message="edited"),
    dict(type="heartbeat"),
    dict(type="resync_required", reason="sequence gap"),
]
KERNEL = [
    dict(type="hello", pid=5, generation=2, version="1"),
    dict(type="request", request_id="r", method="build", params={"name": "ΔP"}),
    dict(type="response", request_id="r", ok=False, error=ERROR),
    dict(
        type="event",
        event="progress",
        payload=dict(job_id="j", stage="solve", iterations=[ROW]),
    ),
]
CHAT = [
    dict(type="delta", text="Hello"),
    dict(type="tool_call", call_id="1", name="inspect_model", arguments={}),
    dict(type="tool_result", call_id="1", result={"dof": 0}),
    dict(type="error", error=ERROR),
    dict(type="done", tool_calls=1),
]
TOOLS = {
    "catalog_search": (
        dict(query="Mixer"),
        dict(entries=[dict(type_id="m:Mixer", kind="unit", name="Mixer")], total=1),
    ),
    "apply_flowsheet_patch": (
        dict(expected_rev=1, ops=OPS),
        dict(**STATE, ok=True, dry_run=False, dof_after=-1),
    ),
    "inspect_model": (
        dict(target="variables"),
        dict(
            total=1,
            projection=dict(
                **STATE,
                dof=0,
                stale_while_running=True,
                variables=[dict(name="U.T", value=325, fixed=True)],
                equations=[dict(name="V.e", active=True, dual=0)],
                streams=[dict(name="a", source="U.outlet", destination="V.inlet")],
            ),
        ),
    ),
    "run_diagnostics": ({}, dict(rev=1, state_seq=2, report=REPORT)),
    "initialize_flowsheet": (dict(strategy="hook"), dict(job_id="j", status="running")),
    "solve_flowsheet": (
        dict(mode="optimize"),
        dict(
            job_id="j",
            status="converged",
            run=dict(
                **STATE,
                job_id="j",
                mode="optimize",
                actor="test",
                status="converged",
                started_at=TIME,
                finished_at=TIME,
                pareto=[dict(epsilon=0.1, status="infeasible")],
            ),
        ),
    ),
    "cancel_job": (dict(job_id="j"), dict(job_id="j", cancelled=True)),
    "snapshot_manage": (
        dict(action="list"),
        dict(snapshots=[dict(**STATE, actor="test", timestamp=TIME, name="s")]),
    ),
    "reload_workspace": ({}, dict(rev=1, state_seq=2, generation=3)),
    "export_python": (
        dict(verify=True),
        dict(path="export_flowsheet.py", verified=True),
    ),
    "exec_kernel_python": (dict(code="print(1)"), dict(stdout="1\n")),
}


WORKSTATION = [
    (
        ExampleSummary,
        dict(
            id="btx",
            title="BTX",
            description="Demo",
            category="Chemical",
            ecosystem="IDAES",
        ),
    ),
    (ExamplesListOutput, dict(examples=[])),
    (LoadExampleInput, dict(id="btx")),
    (
        LoadExampleOutput,
        dict(id="btx", rev=1, state_seq=2, solved=True, needs_layout=True),
    ),
    (
        StudioManifest,
        dict(
            rev=1,
            struct_hash="abc",
            property_packages=[
                dict(
                    name="gas",
                    type_id="idaes.models.properties.modular_properties.base.generic_property:GenericParameterBlock",
                    components=["toluene"],
                    phases=[dict(name="Vap", kind="vapor", eos="peng_robinson")],
                    state_definition="FcTP",
                    used_by=["H101"],
                    provenance=dict(
                        engine="epcsaft 0.2.2",
                        sources=[dict(id="p/1", title="Source", fingerprint="0a")],
                    ),
                )
            ],
            reaction_packages=[
                dict(
                    name="hda_rxn",
                    type_id="idaes.models.properties.modular_properties.base.generic_reaction:GenericReactionParameterBlock",
                    property_package="gas",
                    reactions=[
                        dict(
                            name="R1",
                            kind="rate",
                            stoichiometry={"Vap:toluene": -1.0},
                        )
                    ],
                    used_by=["R101"],
                )
            ],
            units=[
                dict(
                    name="H101",
                    type_id="idaes.models.unit_models.heater:Heater",
                    property_package="gas",
                    ports=[dict(name="inlet", direction="inlet")],
                    energy=[
                        dict(
                            id="H101.heat_duty",
                            unit="H101",
                            kind="heat",
                            variable="fs.H101.control_volume.heat[0.0]",
                            target="H101.control_volume.heat[0.0]",
                        )
                    ],
                )
            ],
        ),
    ),
    (
        PlanRequest,
        dict(message="Add a cooler after Recycle Compressor", provider="builtin"),
    ),
    (
        PlanResponse,
        dict(
            plan=dict(
                plan_id="p1",
                request="Add a cooler",
                summary="Insert cooler",
                planner="builtin",
                rev=1,
                ops=[dict(op="set_spec", target="H101.heat_duty[0]", value=0.0, units="W")],
                assumptions=[
                    dict(
                        key="duty",
                        label="Cooler heat duty",
                        value=0.0,
                        units="W",
                        op_index=0,
                    )
                ],
                changes=[dict(kind="specify", description="Set Cooler heat duty")],
                preview=dict(ok=True, dry_run=True, **STATE),
            ),
            message="",
        ),
    ),
    (
        BuildRequest,
        dict(
            plan=dict(
                plan_id="p1",
                request="Add a cooler",
                summary="Insert cooler",
                planner="builtin",
                rev=1,
                ops=[dict(op="set_spec", target="H101.heat_duty[0]", value=0.0, units="W")],
            ),
            values={"duty": -1000.0},
        ),
    ),
]


def _examples():
    for i, event in enumerate(EVENTS):
        yield WsEvent, dict(
            event, seq=i, rev=1, state_seq=2, actor="test", timestamp=TIME
        )
    for model, items in [
        (FlowsheetOp, OPS),
        (KernelMessage, KERNEL),
        (ChatEvent, CHAT),
    ]:
        for item in items:
            yield model, item
    for tool, samples in TOOLS.items():
        yield from zip(TOOL_MODELS[tool], samples, strict=True)
    yield from WORKSTATION


def _roundtrip(value, seen):
    if isinstance(value, Contract):
        model = type(value)
        assert model.model_validate_json(value.model_dump_json()) == value
        seen.add(model.__name__)
        for _, child in value:
            _roundtrip(child, seen)
    elif isinstance(value, (dict, list)):
        for child in value.values() if isinstance(value, dict) else value:
            _roundtrip(child, seen)


@pytest.mark.unit
def test_roundtrip_all_contracts():
    seen = set()
    for model, sample in _examples():
        adapter = TypeAdapter(model)
        message = adapter.validate_python(sample)
        assert adapter.validate_json(adapter.dump_json(message)) == message
        _roundtrip(message, seen)
    unions = {"FlowsheetOp", "WsEvent", "KernelMessage", "ChatEvent"}
    assert set(export_schema()["$defs"]) == seen | unions | {"JsonValue"}
    assert set(TOOLS) == set(TOOL_MODELS)


@pytest.mark.unit
@pytest.mark.parametrize(
    "union,tag",
    [
        (FlowsheetOp, "op"),
        (WsEvent, "type"),
        (KernelMessage, "type"),
        (ChatEvent, "type"),
    ],
)
def test_unknown_discriminator(union, tag):
    with pytest.raises(ValidationError, match="union_tag_invalid"):
        TypeAdapter(union).validate_python({tag: "unknown"})


@pytest.mark.unit
@pytest.mark.parametrize(
    "ops",
    [
        [],
        [dict(OPS[0], typo=True)],
        [dict(op="set_bounds", target="x", lb=5, ub=2)],
        [dict(op="scale_spec", target="x", factor=0)],
        [dict(op="set_spec", target="x", value=float("nan"))],
    ],
)
def test_invalid_patch(ops):
    with pytest.raises(ValidationError):
        PatchRequest(expected_rev=1, ops=ops)


@pytest.mark.unit
def test_invalid_progress_cannot_fall_back_to_untyped_payload():
    message = dict(
        KERNEL[-1], payload={"job_id": "j", "stage": "solve", "iterations": [{}]}
    )
    with pytest.raises(ValidationError, match="JobProgress"):
        TypeAdapter(KernelMessage).validate_python(message)


@pytest.mark.unit
def test_socket_framing():
    writer, reader = socket.socketpair()
    with writer, reader:
        for sample in KERNEL:
            message = TypeAdapter(KernelMessage).validate_python(sample)
            frame = encode_frame(message)
            assert int.from_bytes(frame[:4], "big") == len(frame) - 4
            assert json.loads(frame[4:]) == message.model_dump(mode="json")
            writer.sendall(frame + frame)
            assert read_frame(reader) == read_frame(reader) == message
        writer.sendall((MAX_FRAME_BYTES + 1).to_bytes(4, "big"))
        writer.close()
        with pytest.raises(ValueError, match="16 MiB"):
            read_frame(reader)
        with pytest.raises(EOFError):
            read_frame(reader)


@pytest.mark.unit
def test_schema_cli(tmp_path):
    jsonschema = pytest.importorskip("jsonschema")
    subprocess.run(
        [sys.executable, "-m", "idaes_studio.contracts", "--out", str(tmp_path)],
        check=True,
    )
    bundle = json.loads(
        (tmp_path / "contracts.schema.json").read_text(encoding="utf-8")
    )
    assert bundle == export_schema()
    validator = jsonschema.Draft202012Validator
    validator.check_schema(bundle)
    for name, tag, examples in [
        ("FlowsheetOp", "op", OPS),
        ("WsEvent", "type", EVENTS),
    ]:
        schema = bundle["$defs"][name]
        assert set(schema["discriminator"]["mapping"]) == {ex[tag] for ex in examples}
        check = validator({"$defs": bundle["$defs"], "$ref": f"#/$defs/{name}"})
        assert not check.is_valid({tag: "unknown"})
    check = validator(bundle)
    for _, example in _examples():
        check.validate(example)


@pytest.mark.unit
def test_mcp_input_budget():
    jsonschema = pytest.importorskip("jsonschema")
    schemas = {name: tool_input_schema(name) for name in TOOL_MODELS}
    assert len(json.dumps(schemas, separators=(",", ":"))) < 12000
    for name, schema in schemas.items():
        jsonschema.Draft202012Validator.check_schema(schema)
        jsonschema.Draft202012Validator(schema).validate(TOOLS[name][0])
    patch = jsonschema.Draft202012Validator(schemas["apply_flowsheet_patch"])
    assert not patch.is_valid(dict(expected_rev=0, ops=[dict(op="unknown")]))
    assert not patch.is_valid(dict(expected_rev=0, ops=[dict(op="add_unit", name="U")]))
