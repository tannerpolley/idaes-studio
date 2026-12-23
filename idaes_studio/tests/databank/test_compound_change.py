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

from pathlib import Path

import pytest
import yaml

pytest.importorskip("fastapi")

from idaes_studio.contracts.ops import PatchRequest
from idaes_studio.kernel.session import KernelSession
from idaes_studio.tests.server.test_server import client_for, post
from idaes_studio.workspace import (
    FlowsheetDocument,
    init_project,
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
        init_project(studio_project_dir, template="epcsaft_flash", name="x")
        doc = load_flowsheet(studio_project_dir)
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


def session(project, **fields):
    """Packages a and b hold the same compounds, in equipment that shares both."""
    ref = {name: dict(property_package={"$ref": name}) for name in "ab"}
    bank = {"$databank": package(["benzene", "toluene"])}
    doc = dict(
        property_packages={name: dict(type_id=GENERIC, config=bank) for name in "ab"},
        units=dict(
            H1=unit("Heater", **ref["a"]),
            H2=unit("Heater", **ref["b"]),
            HX=unit("HeatExchanger", hot_side=ref["a"], cold_side=ref["b"]),
        ),
        **fields,
    )
    save_flowsheet_atomic(project, FlowsheetDocument.model_validate(doc))
    return KernelSession(project)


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


def test_dynamics_entries_are_named(studio_project_dir):
    dynamic = dict(
        t_start=0.0,
        initial_time=0.0,
        t_end=10.0,
        time_units="s",
        discretization=dict(method="dae.finite_difference", nfe=10, scheme="BACKWARD"),
        holdups=[dict(unit="H1", phase="Liq", volume=dict(value=1.0, units="m**3"))],
        disturbances=[
            dict(
                type="step",
                target=dict(unit="H1", variable=variable, component="benzene"),
                start=5.0,
                change=dict(value=0.1, units="dimensionless"),
            )
            # The steady model has no holdup.
            for variable in ("inlet.mole_frac_comp", "control_volume.material_holdup")
        ],
        controllers=[],
    )
    kernel = session(studio_project_dir, dynamic=dynamic)
    with pytest.raises(ValueError) as error:
        swap(kernel)
    for variable in ("inlet.mole_frac_comp", "control_volume.material_holdup"):
        assert f"dynamics entry fs.H1.{variable}[0,benzene]" in str(error.value)


def test_costing_entries_are_named(studio_project_dir):
    source = Path(__file__).parents[1] / "costing" / "benchmark.yaml"
    costing = yaml.safe_load(source.read_text())
    costing = costing.get("costing", costing)
    costing["product"]["target"] = INLET
    kernel = session(studio_project_dir, costing=costing)
    with pytest.raises(ValueError, match="costing entry fs.H1.inlet.mole_frac_comp"):
        swap(kernel)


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
    kernel.document.units["S1"].config["ideal_split_map"] = {"ethanol": "toluene"}
    change = PatchRequest(expected_rev=2, ops=[update("a", ["toluene", "benzene"])])
    with pytest.raises(ValueError, match=r"first: settings of fs\.S1\."):
        kernel.apply_patch(change)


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


def test_stream_between_packages_is_named(studio_project_dir):
    arcs = dict(s=dict(source="H1.outlet", destination="H2.inlet"))
    kernel = session(studio_project_dir, arcs=arcs)
    with pytest.raises(
        ValueError, match="^Cannot change this package alone. fs.s connects"
    ):
        swap(kernel)
    assert swap(kernel, update("b", ["ethanol", "toluene"])).ok
