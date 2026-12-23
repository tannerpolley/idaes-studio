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
"""Change the compounds of a package that equipment already uses."""

from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import pyomo.environ as pyo
import pytest
import yaml

pytest.importorskip("fastapi")

from idaes_studio.contracts.mcp_io import InitializeFlowsheetInput
from idaes_studio.contracts.ops import PatchRequest
from idaes_studio.kernel.session import KernelSession
from idaes_studio.tests.server.test_server import client_for, post
from idaes_studio.workspace import (
    FlowsheetDocument,
    load_flowsheet,
    save_flowsheet_atomic,
)

GENERIC = "idaes.models.properties.modular_properties.base.generic_property:GenericParameterBlock"
UNIT = "idaes.models.unit_models:"
FEEDS = ("FEED_1", "FEED_2")
FRACTION = "{}.mole_frac_comp[0,{}]".format
METHODS = [
    pytest.param("epc_saft", marks=pytest.mark.epcsaft),
    "peng_robinson",
    "ideal",
]
pytestmark = pytest.mark.integration


def package(components, method="peng_robinson", **fields):
    return dict(method=method, components=components, **fields)


def update(name, components, method="peng_robinson", **fields):
    bank = package(components, method, **fields)
    return dict(op="update_property_package", name=name, config={"$databank": bank})


def fix(target, value):
    return dict(op="set_spec", target=target, value=value)


@pytest.fixture
def example(studio_project_dir):
    """The two-feed flash example, with a chosen method and compounds."""

    def create(method, components=("c_1_propanol", "benzene"), extra=()):
        # The template itself needs the Engine, also for the other methods.
        doc = load_flowsheet(Path(__file__).parents[2] / "examples/epcsaft_flash")
        bank = package(list(components), method)
        doc.property_packages["thermo"].config["$databank"] = bank
        data = doc.model_dump()
        data["specs"] += extra
        save_flowsheet_atomic(
            studio_project_dir, FlowsheetDocument.model_validate(data)
        )
        return studio_project_dir

    return create


def patch(client, *ops, status=200, **fields):
    rev = client.get("/api/status").json()["rev"]
    response = client.post(
        "/api/patch", json=dict(expected_rev=rev, ops=list(ops), **fields)
    )
    assert response.status_code == status, response.text
    return response.json()


def targets(project):
    return [s.target for s in load_flowsheet(project).specs]


@pytest.mark.solver
@pytest.mark.parametrize("method", METHODS)
def test_replace_a_compound_and_solve(method, example):
    extra = [
        dict(
            op="set_bounds",
            target="HEATER.outlet.mole_frac_comp[0.0,benzene]",
            lb=0,
            ub=1,
        ),
        dict(
            op="set_spec",
            target="FLASH.inlet.mole_frac_comp[0,benzene]",
            value=0.5,
            fixed=False,
        ),
        dict(op="scale_spec", target=FRACTION("FEED_1", "benzene"), factor=3),
        dict(op="scale_spec", target=FRACTION("FEED_1", "c_1_propanol"), factor=3),
    ]
    project = example(method, extra=extra)
    path = project / "flowsheet.yaml"
    before = path.read_text()
    swap = update("thermo", ["c_1_propanol", "toluene"], method)
    dropped = list(dict.fromkeys(t for t in targets(project) if "benzene" in t))
    kept = [t for t in targets(project) if "benzene" not in t]
    assert len(dropped) == 4
    with client_for(project) as client:
        preview = patch(client, swap, dry_run=True)
        assert path.read_text() == before
        result = patch(client, swap)
        missing = [FRACTION(f, "toluene") for f in FEEDS]
        for output in (preview, result):
            assert output["diff_summary"]["removed_specs"] == dropped
            assert output["diff_summary"]["unspecified"] == missing
            assert output["dof_after"] == 2
        assert targets(project) == kept
        # No fraction is invented or rescaled.
        specs = {
            s.target: s for s in load_flowsheet(project).specs if s.op == "set_spec"
        }
        assert specs[FRACTION("FEED_1", "c_1_propanol")].value == 0.7

        post(client, "undo")
        assert path.read_text() == before
        assert client.get("/api/model").json()["dof"] == 0
        post(client, "redo")
        assert targets(project) == kept
        # 1-Propanol and toluene form an azeotrope near a fraction of 0.7.
        values = {
            FRACTION("FEED_1", "c_1_propanol"): 0.6,
            **dict(zip(missing, (0.4, 0.7))),
        }
        result = patch(client, *(fix(t, v) for t, v in values.items()))
        assert result["dof_after"] == 0
    with client_for(project) as client:
        assert client.get("/api/model").json()["dof"] == 0
        # Auto cannot solve this liquid with Peng–Robinson. Guided can.
        pipeline = "guided" if method == "peng_robinson" else "auto"
        run = post(client, "solve", pipeline=pipeline, wait=True)
        assert run["status"] == "converged", run["error"]
        variables = client.post(
            "/api/inspect", json=dict(target="variables", limit=5000)
        ).json()["projection"]["variables"]
    mixed = {v["name"]: v["value"] for v in variables}
    outlet = "fs.MIXER.mixed_state[0.0].mole_frac_comp[{}]"
    assert mixed[outlet.format("toluene")] == pytest.approx(0.55, abs=1e-6)


@pytest.mark.parametrize("method", METHODS)
def test_released_specification_of_a_dropped_compound(method, example):
    project = example(method)
    with client_for(project) as client:
        release = [dict(op="unfix_spec", target=FRACTION(f, "benzene")) for f in FEEDS]
        assert patch(client, *release)["dof_after"] == 2
        patch(client, update("thermo", ["c_1_propanol", "toluene"], method))
    assert not any("benzene" in t for t in targets(project))


@pytest.mark.parametrize("method", METHODS)
def test_added_compound_lists_what_to_specify(method, example):
    project = example(method)
    before = targets(project)
    with client_for(project) as client:
        result = patch(
            client, update("thermo", ["c_1_propanol", "benzene", "toluene"], method)
        )
    summary = result["diff_summary"]
    assert (result["dof_after"], summary["removed_specs"]) == (2, [])
    assert summary["unspecified"] == [FRACTION(f, "toluene") for f in FEEDS]
    assert targets(project) == before


def test_rejected_edit_changes_nothing(example):
    project = example("peng_robinson")
    path = project / "flowsheet.yaml"
    before = path.read_text()
    with client_for(project) as client:
        status = client.get("/api/status").json()
        liquid = update("thermo", ["c_1_propanol", "toluene"], phases="L")
        error = patch(client, liquid, status=422)["error"]
        assert error["message"].startswith(
            "fs.FLASH.split Cannot perform ideal separation."
        )
        after = client.get("/api/status").json()
        assert path.read_text() == before
        for key in ("rev", "state_seq", "struct_hash", "dof", "undo_depth"):
            assert after[key] == status[key]
        # The kernel's own document still holds the entries as well.
        result = patch(client, update("thermo", ["c_1_propanol", "toluene"]))
        removed = result["diff_summary"]["removed_specs"]
        assert removed == [FRACTION(f, "benzene") for f in FEEDS]


def unit(kind, **config):
    return dict(type_id=UNIT + kind, config=config)


def session(project, units=None, bank=None, **fields):
    """Packages a and b hold the same compounds, in equipment that shares both."""
    ref = {name: dict(property_package={"$ref": name}) for name in "ab"}
    bank = {"$databank": package(["benzene", "toluene"], **bank or {})}
    doc = dict(
        property_packages={name: dict(type_id=GENERIC, config=bank) for name in "ab"},
        units=units
        or dict(
            H1=unit("Heater", **ref["a"]),
            H2=unit("Heater", **ref["b"]),
            HX=unit("HeatExchanger", hot_side=ref["a"], cold_side=ref["b"]),
        ),
        **fields,
    )
    save_flowsheet_atomic(project, FlowsheetDocument.model_validate(doc))
    return KernelSession(project)


def edit(kernel, *ops, **fields):
    request = PatchRequest(expected_rev=kernel.rev, ops=list(ops), **fields)
    return kernel.apply_patch(request)


def components(kernel):
    return sorted(c.name for c in kernel.model.component_objects())


@contextmanager
def unchanged(kernel):
    """A preview or refusal keeps the model, the file and the earlier snapshots."""

    def state():
        variables = kernel.model.component_data_objects(pyo.Var)
        return (
            components(kernel),
            {v.name: (v.value, v.fixed, v.lb, v.ub) for v in variables},
            (kernel.project_dir / "flowsheet.yaml").read_text(),
            kernel.document.model_dump(),
        )

    name = f"before-{uuid4().hex}"
    kernel._dispatch("snapshot_manage", dict(action="save", name=name))
    before = state()
    yield
    assert state() == before
    kernel._dispatch("snapshot_manage", dict(action="restore", name=name))
    assert state() == before


def swap(kernel, *ops, name="a"):
    change = update(name, ["toluene", "ethanol"])
    return kernel.apply_patch(PatchRequest(expected_rev=0, ops=[change, *ops]))


def test_only_the_edited_package_loses_specifications(studio_project_dir):
    paths = [
        "HX.hot_side_inlet.mole_frac_comp[0,benzene]",
        "fs.HX.hot_side.properties_out[0].mole_frac_comp['benzene']",
        "HX.cold_side_inlet.mole_frac_comp[0,benzene]",
        "H2.inlet.mole_frac_comp[0,benzene]",
        "H1.inlet.mole_frac_comp[0,toluene]",
        "a.benzene.omega",
        "b.benzene.omega",
    ]
    kernel = session(studio_project_dir, specs=[fix(p, 0.2) for p in paths])
    summary = swap(kernel).diff_summary
    assert summary["removed_specs"] == [paths[0], paths[1], paths[5]]
    assert targets(studio_project_dir) == [*paths[2:5], paths[6]]
    assert summary["unspecified"] == [
        "HX.hot_side_inlet.mole_frac_comp[0,ethanol]",
        "fs.HX.hot_side.properties_out[0].mole_frac_comp['ethanol']",
        "H1.inlet.mole_frac_comp[0,ethanol]",
    ]


INLET = "H1.inlet.mole_frac_comp[0,benzene]"


@pytest.mark.parametrize(
    "optimization",
    [
        dict(decisions=[INLET]),
        dict(objective=dict(target="fs." + INLET)),
        dict(inequalities=[dict(name="lim", target=INLET, sense="<=", value=1)]),
    ],
)
def test_optimization_entries_are_named(optimization, studio_project_dir):
    kernel = session(studio_project_dir, optimization=optimization)
    before = (studio_project_dir / "flowsheet.yaml").read_text()
    with pytest.raises(ValueError) as error:
        swap(kernel)
    assert str(error.value) == (
        "Cannot remove Benzene while other entries use it. Change or remove these "
        f"first: optimization setting fs.{INLET}."
    )
    assert (studio_project_dir / "flowsheet.yaml").read_text() == before
    # The same entry does not concern the other package.
    assert swap(kernel, name="b").ok


def test_optimization_entry_removed_in_the_same_edit(studio_project_dir):
    kernel = session(studio_project_dir, optimization=dict(decisions=[INLET]))
    assert swap(kernel, dict(op="remove_decision", target=INLET)).ok


def dynamics(unit="H1"):
    return dict(
        t_start=0.0,
        initial_time=0.0,
        t_end=10.0,
        time_units="s",
        discretization=dict(method="dae.finite_difference", nfe=10, scheme="BACKWARD"),
        holdups=[dict(unit=unit, phase="Liq", volume=dict(value=1.0, units="m**3"))],
        disturbances=[
            dict(
                type="step",
                target=dict(
                    unit=unit, variable="inlet.mole_frac_comp", component="benzene"
                ),
                start=5.0,
                change=dict(value=0.1, units="dimensionless"),
            )
        ],
        controllers=[],
    )


def costing(target):
    source = Path(__file__).parents[1] / "costing" / "benchmark.yaml"
    data = yaml.safe_load(source.read_text())
    data = data.get("costing", data)
    data["product"]["target"] = target
    return data


def test_dynamics_entries_are_named(studio_project_dir):
    kernel = session(studio_project_dir, dynamic=dynamics())
    with pytest.raises(ValueError, match="dynamics entry fs.H1.inlet.mole_frac_comp"):
        swap(kernel)


def test_costing_entries_are_named(studio_project_dir):
    kernel = session(studio_project_dir, costing=costing(INLET))
    with pytest.raises(ValueError, match="costing entry fs.H1.inlet.mole_frac_comp"):
        swap(kernel)


def separator(basis, *outlets, **config):
    split = {"$ref": f"{UNIT[:-1]}.separator:SplittingType.{basis}"}
    return unit(
        "Separator",
        property_package={"$ref": "a"},
        outlet_list=list(outlets),
        split_basis=split,
        **config,
    )


def ideal(basis, split_map):
    outlets = split_map.values()
    return separator(basis, *outlets, ideal_separation=True, ideal_split_map=split_map)


def test_equipment_settings_are_named(studio_project_dir):
    kernel = session(studio_project_dir)
    config = {
        "property_package": {"$ref": "a"},
        # Port names may equal the name of a compound.
        "outlet_list": ["benzene", "toluene"],
    }
    add = dict(op="add_unit", name="S1", type_id=UNIT + "Separator", config=config)
    kernel.apply_patch(PatchRequest(expected_rev=0, ops=[add]))
    change = PatchRequest(expected_rev=1, ops=[update("a", ["toluene", "ethanol"])])
    assert kernel.apply_patch(change).ok
    split = ideal("componentFlow", {"toluene": "benzene", "ethanol": "toluene"})
    edit(kernel, dict(op="update_unit", name="S1", config=split["config"]))
    with unchanged(kernel):
        with pytest.raises(ValueError, match=r"first: settings of fs\.S1\."):
            edit(kernel, update("a", ["toluene", "benzene"]))


@pytest.mark.parametrize(
    "split, index, removed, unspecified",
    [
        ("totalFlow", "benzene", False, []),
        ("phaseFlow", "benzene,Liq", False, []),
        ("componentFlow", "benzene,toluene", False, ["benzene,ethanol"]),
        ("componentFlow", "benzene,benzene", True, ["benzene,ethanol"]),
        ("phaseComponentFlow", "benzene,Liq,toluene", False, ["benzene,Liq,ethanol"]),
        ("phaseComponentFlow", "benzene,Liq,benzene", True, ["benzene,Liq,ethanol"]),
    ],
)
@pytest.mark.parametrize("other", ["toluene", "ethanol"])
def test_outlet_named_after_a_compound(
    split, index, removed, unspecified, other, studio_project_dir
):
    path = f"S1.split_fraction[0,{index}]"
    kernel = session(studio_project_dir)
    config = {
        "property_package": {"$ref": "a"},
        "outlet_list": ["benzene", other],
        "split_basis": {
            "$ref": "idaes.models.unit_models.separator:SplittingType." + split
        },
    }
    add = dict(op="add_unit", name="S1", type_id=UNIT + "Separator", config=config)
    kernel.apply_patch(PatchRequest(expected_rev=0, ops=[add, fix(path, 0.3)]))
    change = update("a", ["toluene", "ethanol"])
    result = kernel.apply_patch(PatchRequest(expected_rev=1, ops=[change]))
    summary = result.diff_summary
    assert summary["removed_specs"] == ([path] if removed else [])
    # Only the compound is replaced, not the outlet.
    expected = [f"S1.split_fraction[0,{i}]" for i in unspecified]
    assert summary["unspecified"] == expected
    assert targets(studio_project_dir) == ([] if removed else [path])


def test_decision_on_an_outlet_named_after_a_compound(studio_project_dir):
    path = "S1.split_fraction[0,benzene]"
    kernel = session(studio_project_dir)
    config = {
        "property_package": {"$ref": "a"},
        "outlet_list": ["benzene", "toluene"],
    }
    add = dict(op="add_unit", name="S1", type_id=UNIT + "Separator", config=config)
    kernel.apply_patch(PatchRequest(expected_rev=0, ops=[add]))
    kernel.document.optimization.decisions.append(path)
    change = PatchRequest(expected_rev=1, ops=[update("a", ["toluene", "ethanol"])])
    assert kernel.apply_patch(change).ok


def test_released_specification_is_not_requested(studio_project_dir):
    outlet = "H1.outlet.mole_frac_comp[0,benzene]"
    specs = [
        fix(INLET, 0.2),
        dict(op="unfix_spec", target=INLET),
        fix(outlet, 0.2),
        # Another spelling of the same variable.
        fix("fs.H1.outlet.mole_frac_comp[0.0,'benzene']", 0.2),
    ]
    kernel = session(studio_project_dir, specs=specs)
    assert swap(kernel).diff_summary["unspecified"] == [
        "H1.outlet.mole_frac_comp[0,ethanol]"
    ]


def test_variable_that_a_failed_run_fixed_is_not_requested(studio_project_dir):
    specs = [fix(INLET, 0.2), dict(op="unfix_spec", target=INLET)]
    kernel = session(studio_project_dir, specs=specs)
    kernel.model.fs.H1.inlet.mole_frac_comp[0, "benzene"].fix()
    assert swap(kernel).diff_summary["unspecified"] == []


KEPT = "H1.inlet.mole_frac_comp[0,toluene]"
NEW = "H1.inlet.mole_frac_comp[0,ethanol]"


@pytest.mark.parametrize(
    "ops, removed, unspecified",
    [
        ([fix("fs.H1.inlet.mole_frac_comp[0.0,'benzene']", 0.5)], True, [NEW]),
        ([fix(KEPT, 0.5)], True, [NEW]),
        ([dict(op="unfix_spec", target=INLET)], True, []),
        ([dict(op="remove_spec", target=INLET)], False, []),
        ([fix(NEW, 0.5)], True, []),
    ],
)
def test_specifications_in_the_same_edit(ops, removed, unspecified, studio_project_dir):
    kernel = session(studio_project_dir, specs=[fix(INLET, 0.2)])
    change = update("a", ["toluene", "ethanol"])
    for request in ([*ops, change], [change, *ops]):
        summary = kernel.apply_patch(
            PatchRequest(expected_rev=0, ops=request, dry_run=True)
        ).diff_summary
        assert bool(summary["removed_specs"]) == removed
        assert summary["unspecified"] == unspecified
    assert kernel.apply_patch(PatchRequest(expected_rev=0, ops=request)).ok
    assert not any("benzene" in t for t in targets(studio_project_dir))


def test_stream_named_after_a_compound(studio_project_dir):
    kernel = session(studio_project_dir)
    streams = {n: {"property_package": {"$ref": "a"}} for n in ("benzene", "other")}
    config = dict(number_of_finite_elements=1, streams=streams)
    add = dict(op="add_unit", name="MC", type_id=UNIT + "MSContactor", config=config)
    kernel.apply_patch(PatchRequest(expected_rev=0, ops=[add]))
    change = PatchRequest(expected_rev=1, ops=[update("a", ["toluene", "ethanol"])])
    assert kernel.apply_patch(change).ok


def heater(name="a"):
    return unit("Heater", property_package={"$ref": name})


@pytest.mark.parametrize("name", ["benzene", "U"])
def test_stream_between_packages_is_named(name, studio_project_dir):
    arcs = dict(s=dict(source=f"{name}.outlet", destination="H2.inlet"))
    units = {name: heater(), "H2": heater("b")}
    kernel = session(studio_project_dir, units, arcs=arcs)
    for new in (["toluene", "ethanol"], ["benzene", "toluene", "ethanol"]):
        with (
            unchanged(kernel),
            pytest.raises(
                ValueError, match="^Cannot change this package alone. fs.s connects"
            ),
        ):
            edit(kernel, update("a", new))
    assert swap(kernel, update("b", ["ethanol", "toluene"])).ok


# A name that equals a removed or an added compound decides nothing.
NAMES = pytest.mark.parametrize("name", ["benzene", "ethanol", "other"])
SWAP = ["toluene", "ethanol"]


@NAMES
@pytest.mark.parametrize(
    "block, target, ops",
    [
        (
            lambda n: separator("phaseFlow", n, "rest"),
            "S.split_fraction[0,{},Vap]",
            [update("a", SWAP, phases="L")],
        ),
        (
            lambda n: separator("phaseComponentFlow", n, "rest"),
            "S.split_fraction[0,{},Vap,benzene]",
            [update("a", SWAP, phases="L")],
        ),
        (
            lambda n: separator("totalFlow", n, "rest"),
            "S.split_fraction[0,{}]",
            [
                update("a", SWAP),
                dict(op="update_unit", name="S", config={"outlet_list": ["new", "r"]}),
            ],
        ),
        (None, "{}.inlet.flow_mol[0]", [update("a", SWAP, state="FcTP")]),
        (None, "a.PR_kappa[toluene,toluene]", [update("a", SWAP, "ideal")]),
    ],
    ids=["phase", "phase_and_compound", "outlet", "state", "method"],
)
def test_loss_through_another_change_is_refused(
    name, block, target, ops, studio_project_dir
):
    units = {"S": block(name)} if block else {name: heater()}
    path = target.format(name)
    kernel = session(studio_project_dir, units, specs=[fix(path, 0.3)])
    with unchanged(kernel):
        with pytest.raises(ValueError, match="^Expected a scalar component") as error:
            edit(kernel, *ops)
    assert path in str(error.value)


@NAMES
@pytest.mark.parametrize(
    "section",
    [
        lambda t: dict(optimization=dict(decisions=[t])),
        lambda t: dict(costing=costing(t)),
        lambda t: dict(dynamic=dynamics(t.split(".")[0])),
    ],
    ids=["optimization", "costing", "dynamics"],
)
@pytest.mark.parametrize(
    "block, target, ops",
    [
        (None, "{}.inlet.mole_frac_comp[0,benzene]", [update("a", SWAP, state="FcTP")]),
        (
            lambda n: separator("componentFlow", n, "rest"),
            "S.split_fraction[0,{},benzene]",
            [
                update("a", SWAP),
                dict(op="update_unit", name="S", config={"outlet_list": ["new", "r"]}),
            ],
        ),
    ],
    ids=["state", "outlet"],
)
def test_setting_lost_through_another_change_is_refused(
    name, section, block, target, ops, studio_project_dir
):
    """Studio validates these sections only when it uses them."""
    units = {"S": block(name)} if block else {name: heater()}
    path = target.format(name)
    if block and "dynamic" in section(path):
        pytest.skip("A disturbance has no outlet index.")
    kernel = session(studio_project_dir, units, **section(path))
    with unchanged(kernel), pytest.raises(ValueError, match="in use") as error:
        edit(kernel, *ops)
    assert path in str(error.value)


@NAMES
@pytest.mark.parametrize(
    "fields, entry",
    [
        (dict(phases="L", state="FcTP"), "{}.inlet.flow_mol."),
        (dict(phases="V"), "{} (Liq holdup)."),
    ],
    ids=["state", "phase"],
)
@pytest.mark.parametrize("control", [False, True], ids=["disturbance", "controller"])
def test_dynamics_lost_through_another_change_is_refused(
    name, fields, entry, control, studio_project_dir
):
    """These entries name no compound."""
    plan = dynamics(name)
    flow = dict(unit=name, variable="inlet.flow_mol")
    plan["disturbances"][0].update(target=flow, change=dict(value=0.1, units="mol/s"))
    if control:
        plan["disturbances"] = []
        controller = dict(id="C", controller_type="P", mv=flow, antiwindup="NONE")
        controller["cv"] = dict(unit=name, variable="outlet.temperature")
        controller["setpoint"] = dict(value=350, units="K")
        controller["gain_p"] = dict(value=1, units="mol/s/K")
        plan["controllers"] = [controller]
    liquid = dict(phases="L")
    kernel = session(studio_project_dir, {name: heater()}, liquid, dynamic=plan)
    with unchanged(kernel), pytest.raises(ValueError, match="in use") as error:
        edit(kernel, update("a", SWAP, **fields))
    assert str(error.value).endswith(f"dynamics entry fs.{entry.format(name)}")
    # The plan fits the new compounds alone.
    assert edit(kernel, update("a", SWAP, **liquid)).ok


@NAMES
def test_new_outlet_is_not_a_compound_to_specify(name, studio_project_dir):
    """The split map fits only the new compounds, so nothing shows what they add."""
    kernel = session(
        studio_project_dir,
        {
            "S": ideal("componentFlow", {"benzene": "o", "toluene": "p"}),
            "T": separator("totalFlow", name, "rest"),
        },
        specs=[fix(f"T.split_fraction[0,{name}]", 0.4)],
    )
    split = {"ethanol": "o", "toluene": "p"}
    outlets = [name, "ethanol" if name != "ethanol" else "benzene", "rest"]
    result = edit(
        kernel,
        update("a", SWAP),
        dict(op="update_unit", name="S", config={"ideal_split_map": split}),
        dict(op="update_unit", name="T", config={"outlet_list": outlets}),
    )
    assert result.diff_summary["removed_specs"] == []
    assert result.diff_summary["unspecified"] == []


@NAMES
@pytest.mark.parametrize(
    "block",
    [
        lambda n: ideal("phaseFlow", {"Vap": n, "Liq": "rest"}),
        lambda n: unit(
            "MSContactor",
            number_of_finite_elements=1,
            streams={s: {"property_package": {"$ref": "a"}} for s in (n, "rest")},
            interacting_streams=[[n, "rest"]],
        ),
    ],
    ids=["phase_split", "interacting_streams"],
)
def test_settings_without_compounds_are_kept(name, block, studio_project_dir):
    kernel = session(studio_project_dir, {"U": block(name)})
    assert edit(kernel, update("a", SWAP)).ok


REACTION = """
from pyomo.environ import units as u
from idaes.models.properties.modular_properties.base.utility import ConcentrationForm
from idaes.models.properties.modular_properties.reactions.dh_rxn import constant_dh_rxn
from idaes.models.properties.modular_properties.reactions.rate_constant import arrhenius
from idaes.models.properties.modular_properties.reactions.rate_forms import (
    power_law_rate,
)
rates = {
    "R1": {
        "stoichiometry": {("Vap", "benzene"): -1, ("Vap", "toluene"): 1},
        "heat_of_reaction": constant_dh_rxn,
        "rate_constant": arrhenius,
        "rate_form": power_law_rate,
        "concentration_form": ConcentrationForm.moleFraction,
        "parameter_data": {
            "dh_rxn_ref": (0, u.J / u.mol),
            "arrhenius_const": (1, u.mol / u.m**3 / u.s),
            "energy_activation": (0, u.J / u.mol),
        },
    }
}
base = {"time": u.s, "length": u.m, "mass": u.kg, "amount": u.mol, "temperature": u.K}
"""


@NAMES
def test_reaction_with_a_removed_compound_is_named(name, studio_project_dir):
    (studio_project_dir / "custom").mkdir(exist_ok=True)
    (studio_project_dir / "custom" / "rx.py").write_text(REACTION)
    config = dict(
        property_package={"$ref": "a"},
        base_units={"$ref": "custom.rx.base"},
        rate_reactions={"$ref": "custom.rx.rates"},
    )
    kind = GENERIC.replace(
        "generic_property:GenericParameterBlock",
        "generic_reaction:GenericReactionParameterBlock",
    )
    reactions = {name: dict(type_id=kind, config=config)}
    kernel = session(studio_project_dir, reaction_packages=reactions)
    with unchanged(kernel), pytest.raises(ValueError) as error:
        edit(kernel, update("a", SWAP))
    assert f"first: reaction package fs.{name}. Reported error: " in str(error.value)
    assert "unrecognised component benzene" in str(error.value)


@NAMES
def test_component_split_changed_with_the_compounds(name, studio_project_dir):
    split = ideal("componentFlow", {"benzene": name, "toluene": "rest"})
    units = {"S": split, "H1": heater()}
    kernel = session(studio_project_dir, units, specs=[fix(INLET, 0.4)])
    with unchanged(kernel), pytest.raises(ValueError, match=r"first: settings of fs.S"):
        edit(kernel, update("a", SWAP))
    new = {"ideal_split_map": {"ethanol": name, "toluene": "rest"}}
    ops = [update("a", SWAP), dict(op="update_unit", name="S", config=new)]
    # The old compounds do not fit the new map, so there is nothing to compare.
    with unchanged(kernel), pytest.raises(ValueError, match="cannot tell") as error:
        edit(kernel, *ops)
    assert f"remove {INLET}. Remove these" in str(error.value)
    summary = edit(kernel, *ops, dict(op="remove_spec", target=INLET)).diff_summary
    assert summary["removed_specs"] == summary["unspecified"] == []


@pytest.mark.parametrize("name, accepted", [("a", True), ("b", False)])
def test_on_demand_property_is_not_added(name, accepted, studio_project_dir):
    target = "H2.control_volume.properties_out[0].log_mole_frac_comp[benzene]"
    limit = dict(name="lim", target=target, sense=">=", value=-2.0)
    optimization = dict(inequalities=[limit])
    kernel = session(studio_project_dir, optimization=optimization)
    change = update(name, SWAP)
    if not accepted:
        with unchanged(kernel), pytest.raises(ValueError, match="setting fs.H2"):
            edit(kernel, change)
        return
    with unchanged(kernel):
        assert edit(kernel, change, dry_run=True).ok
    edit(kernel, change)
    assert components(kernel) == components(KernelSession(studio_project_dir))


SPECIES = """
import pyomo.environ as pyo
from idaes.core import declare_process_block_class
from idaes.models.unit_models.heater import HeaterData

@declare_process_block_class("Copied")
class CopiedData(HeaterData):
    def build(self):
        super().build()
        self.species = pyo.Set(
            initialize=list(self.control_volume.properties_out.component_list)
        )
        self.tag = pyo.Set(initialize=["benzene", "w"])
        self.f = pyo.Var(self.tag, self.species, initialize=1)
"""


def test_custom_unit_with_its_own_species(studio_project_dir):
    (studio_project_dir / "custom").mkdir(exist_ok=True)
    (studio_project_dir / "custom" / "cs.py").write_text(SPECIES)
    units = {"K": {**heater(), "type_id": "custom.cs:Copied"}}
    specs = [fix("K.f[benzene,toluene]", 1), fix("K.f[w,benzene]", 1)]
    kernel = session(studio_project_dir, units, specs=specs)
    summary = edit(kernel, update("a", SWAP)).diff_summary
    assert summary["removed_specs"] == ["K.f[w,benzene]"]
    assert summary["unspecified"] == ["K.f[benzene,ethanol]", "K.f[w,ethanol]"]


def guess(**fractions):
    state = dict(flow_mol=1.0, temperature=350.0, pressure=1e5)
    return dict(state, mole_frac_comp=fractions)


OLD = guess(benzene=0.5, toluene=0.5)
PHASES = {p: dict(benzene=1.0, toluene=1.0) for p in ("Liq", "Vap")}


@pytest.mark.parametrize(
    "options, fields, new, refused",
    [
        (dict(state_args=OLD), {}, SWAP, "state_args.mole_frac_comp"),
        (dict(state_args_1=OLD), {}, SWAP, "state_args_1.mole_frac_comp"),
        *(
            (dict(state_args={s: OLD}), {}, SWAP, f"state_args.{s}.mole_frac_comp")
            for s in ("benzene", "ethanol", "other")
        ),
        (
            dict(state_args=dict(flow_mol_phase_comp=PHASES)),
            dict(bank=dict(state="FpcTP")),
            SWAP,
            "state_args.flow_mol_phase_comp",
        ),
        (dict(state_args=OLD), dict(targets=["H1"]), SWAP, "state_args.mole_frac_comp"),
        (dict(state_args=OLD), dict(targets=["H2"]), SWAP, None),
        # Every compound needs a value, also one that the edit only adds.
        (
            dict(state_args=OLD),
            {},
            ["benzene", "toluene", "ethanol"],
            "state_args.mole_frac_comp",
        ),
        (dict(state_args=OLD), {}, ["toluene"], "state_args.mole_frac_comp"),
        (dict(state_args=guess(benzene=0.5, toluene=0.5, ethanol=0)), {}, SWAP, None),
        # These fit neither the old nor the new compounds.
        (dict(state_args=guess(toluene=0.5)), {}, SWAP, None),
        (dict(state_args=dict(benzene=dict(flow_mol=1.0))), {}, SWAP, None),
    ],
)
def test_initial_values_of_removed_and_added_compounds(
    options, fields, new, refused, studio_project_dir
):
    fields = dict(fields)
    bank = fields.pop("bank", {})
    initialization = dict(strategy="legacy", options=options, **fields)
    units = {"H1": heater(), "H2": heater("b")}
    kernel = session(studio_project_dir, units, bank, initialization=initialization)
    change = update("a", new, **bank)
    if refused is None:
        assert edit(kernel, change).ok
        return
    with unchanged(kernel), pytest.raises(ValueError) as error:
        edit(kernel, change)
    assert str(error.value) == (
        "Initial values do not fit the new compounds. Change or remove these first: "
        f"initialization option {refused}."
    )


@pytest.mark.solver
def test_initialization_runs_after_the_initial_values_change(studio_project_dir):
    settings = dict(strategy="legacy", options=dict(state_args=OLD))
    kernel = session(
        studio_project_dir,
        {"H1": heater()},
        specs=[fix("H1.heat_duty[0]", 0)],
        initialization=settings,
    )
    new = dict(options=dict(state_args=guess(toluene=0.5, ethanol=0.5)))
    edit(kernel, update("a", SWAP), dict(op="update_init_config", config=new))
    kernel._job_id, kernel._actor = "init", "test"
    settings = InitializeFlowsheetInput(**kernel.document.initialization, wait=True)
    run = kernel._run_job(settings)
    assert run.status == "converged", run.error
