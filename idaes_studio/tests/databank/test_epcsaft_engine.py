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
"""Compare ePC-SAFT flowsheets with direct Engine calls that share no Studio code."""

import asyncio
import json
import subprocess
import sys
from contextlib import contextmanager

import pytest

from idaes_studio.adapters.snapshots import SnapshotStore
from idaes_studio.databank import epcsaft_store, store, validate_package
from idaes_studio.kernel.ipc import KernelClient
from idaes_studio.workspace import (
    FlowsheetDocument,
    export_python,
    init_project,
    save_flowsheet_atomic,
)

pytestmark = pytest.mark.epcsaft
UNIT = "idaes.models.unit_models:"
GENERIC = "idaes.models.properties.modular_properties.base.generic_property:GenericParameterBlock"
P = 101325.0
# Packet, Engine label and pure-component data, written out so that a wrong
# lookup in Studio cannot also change the reference.
RECORDS = {
    "benzene": ("feos-gross-sadowski-2001/1", "benzene"),
    "toluene": ("feos-gross-sadowski-2001/1", "toluene"),
    "c_1_propanol": ("feos-gross-sadowski-2002/1", "1-propanol"),
    "ethanol": ("feos-gross-sadowski-2002/1", "ethanol"),
    "n_butane": ("feos-gross-sadowski-2001/1", "butane"),
}
CASES = {
    "propanol_benzene": (["c_1_propanol", "benzene"], 353.0, None, 0.02),
    "benzene_toluene": (["benzene", "toluene"], 368.0, 0.0, 0.0),
}
FEEDS = ((0.7, 310.0), (0.3, 320.0))


class Native:
    """The Engine with its own component labels and thermochemistry by hand."""

    def __init__(self, keys, kij):
        import epcsaft

        selection = {}
        for key in keys:
            packet, label = RECORDS[key]
            selection.setdefault(packet, []).append(label)
        labels = {k: RECORDS[k][1] for k in keys}
        self.model = epcsaft.Mixture(
            epcsaft.Parameters.from_packets(
                epcsaft.installed_packet_root(),
                list(selection.items()),
                k_ij={tuple(labels.values()): kij},
            )
        )
        self.keys, self.labels = keys, labels
        self.order = [list(labels.values()).index(i) for i in self.model.component_ids]

    def state(self, T, x, phase, pressure=P):
        return self.model.state(
            T=T, P=pressure, x=[x[i] for i in self.order], phase=phase
        )

    def enthalpy(self, T, x, phase, pressure=P):
        R = 8.314462618
        ideal = 0
        for fraction, key in zip(x, self.keys):
            d = store.compound_data(key)
            cp = sum(
                a * (T ** (k + 1) - 298.15 ** (k + 1)) / (k + 1)
                for k, a in enumerate(d["cp_ig"]["a"])
            )
            ideal += fraction * (d["hf_vap"]["value"] + R * cp)
        return ideal + self.state(T, x, phase, pressure).residual_enthalpy

    def flash(self, T, pressure=P, z=(0.5, 0.5)):
        """Return the vapor fraction, liquid and vapor compositions."""
        from epcsaft import equilibrium as eq

        result = eq.solve_equilibrium(
            self.model,
            eq.Problem(
                T=T,
                P=pressure,
                feed=eq.Amounts(dict(zip(self.labels.values(), z))),
                phases=[
                    eq.Phase("liquid", kind="liquid"),
                    eq.Phase("vapor", kind="vapor"),
                ],
                row_tolerance=1e-12,
            ),
        )
        assert result.success, result.message
        x = result.mole_fractions
        back = [self.order.index(i) for i in range(2)]
        return result.amounts[1], [x[i] for i in back], [x[2 + i] for i in back]


def block(kind, **config):
    return dict(
        type_id=UNIT + kind, config={"property_package": {"$ref": "thermo"}, **config}
    )


def fix(target, value):
    return dict(target=target, value=value)


def package(**spec):
    return dict(type_id=GENERIC, config={"$databank": dict(method="epc_saft", **spec)})


def feed(name, keys, x, T, flow, state="FTPx"):
    outlet = name + ".outlet."
    specs = [fix(outlet + "temperature[0]", T), fix(outlet + "pressure[0]", P)]
    fractions = dict(zip(keys, (x, 1 - x)))
    if state == "FcTP":
        return specs + [
            fix(f"{outlet}flow_mol_comp[0,{k}]", flow * v) for k, v in fractions.items()
        ]
    return [
        *specs,
        fix(outlet + "flow_mol[0]", flow),
        *(fix(f"{outlet}mole_frac_comp[0,{k}]", v) for k, v in fractions.items()),
    ]


def flowsheet(keys, T, kij=None, state="FTPx", method="epc_saft"):
    """Two feeds, a mixer, a heater and an adiabatic flash."""
    spec = dict(components=keys, state=state)
    if kij is not None:
        spec["bips"] = [dict(pair=keys, kij=kij)]
    if method != "epc_saft":
        spec["bounds"] = {"temperature": [298.15, T, 500]}
    thermo = package(**spec)
    thermo["config"]["$databank"]["method"] = method
    return FlowsheetDocument(
        property_packages={"thermo": thermo},
        units=dict(
            f1=block("Feed"),
            f2=block("Feed"),
            mixer=block("Mixer", inlet_list=["a", "b"]),
            heater=block("Heater"),
            flash=block("Flash"),
        ),
        arcs={
            f"s{i}": dict(source=a, destination=b)
            for i, (a, b) in enumerate(
                (
                    ("f1.outlet", "mixer.a"),
                    ("f2.outlet", "mixer.b"),
                    ("mixer.outlet", "heater.inlet"),
                    ("heater.outlet", "flash.inlet"),
                )
            )
        },
        specs=[
            *feed("f1", keys, *FEEDS[0], 0.5, state),
            *feed("f2", keys, *FEEDS[1], 0.5, state),
            fix("heater.outlet.temperature[0]", T),
            fix("flash.deltaP[0]", 0),
            fix("flash.heat_duty[0]", 0),
        ],
    )


@contextmanager
def kernel(project):
    """A separate process, as in Studio. A native failure cannot end the tests."""
    with KernelClient(project, allow_exec=True) as client:

        def call(method, **params):
            reply = client.request(method, params, timeout=120)
            assert reply.ok, reply.error
            return reply.result

        yield call


def initialize_and_solve(call):
    started = call("initialize")
    assert started["status"] == "converged", started["error"]
    solved = call("solve", pipeline="direct")
    assert solved["status"] == "converged", solved["error"]
    return solved["run"]


READ = """
v = pyo.value
keys = list(fs.thermo.component_list)
out = fs.flash.control_volume.properties_out[0]
feeds = [fs.f1.properties[0], fs.f2.properties[0]]
def flow(s, j):
    return sum(v(s.get_material_flow_terms(p, j)) for p in ("Liq", "Vap"))
def energy(s):
    return sum(v(s.get_enthalpy_flow_terms(p)) for p in ("Liq", "Vap"))
duty = v(fs.heater.heat_duty[0]) + v(fs.flash.heat_duty[0])
result = dict(
    T=v(out.temperature), P=v(out.pressure), Teq=v(out._teq["Vap", "Liq"]), duty=duty,
    split=[v(out.phase_frac["Vap"]),
           *(v(out.mole_frac_phase_comp[p, j]) for p in ("Liq", "Vap") for j in keys)],
    material=[sum(flow(s, j) for s in feeds) - flow(out, j) for j in keys],
    energy=(sum(map(energy, feeds)) + duty - energy(out)) / duty,
)
"""


def read(call):
    return call("exec_kernel_python", code=READ)["result"]


def compare(result, name):
    """Check a solved flowsheet against the native split, duty and balances."""
    keys, T, _, kij = CASES[name]
    native = Native(keys, kij)
    pressure = result["P"]
    # The mixer takes a smoothed minimum of its inlet pressures.
    assert pressure == pytest.approx(P, abs=1e-3)

    def split(T):
        vapor, x, y = native.flash(T, pressure)
        return [vapor, *x, *y]

    vapor, x, y = native.flash(T, pressure)
    duty = vapor * native.enthalpy(T, y, "vapor", pressure)
    duty += (1 - vapor) * native.enthalpy(T, x, "liquid", pressure)
    duty -= sum(0.5 * native.enthalpy(t, [z, 1 - z], "liquid") for z, t in FEEDS)
    at_equilibrium = split(result["Teq"])
    print(
        name,
        json.dumps(
            dict(result, at_T=split(T), at_Teq=at_equilibrium, native_duty=duty)
        ),
    )
    assert result["T"] == pytest.approx(T, abs=1e-9)
    # SmoothVLE solves the split at Teq, about 1e-5 K from T.
    assert result["split"] == pytest.approx(at_equilibrium, abs=1e-9)
    assert result["split"] == pytest.approx(split(T), abs=5e-6)
    assert result["duty"] == pytest.approx(duty, rel=5e-6)
    assert result["material"] == pytest.approx([0, 0], abs=1e-9)
    assert abs(result["energy"]) < 1e-8


@pytest.mark.component
def test_databank():
    info = store.info()
    method = next(m for m in info.methods if m.id == "epc_saft")
    assert method.selectable
    compounds = store.search(limit=200).items + store.search(limit=200, offset=200).items
    keys = {c.id for c in compounds if c.epc_saft_data}
    assert len(keys) == 74 and RECORDS.keys() <= keys
    result = validate_package(
        dict(method="epc_saft", components=["n_butane", "ethanol"])
    )
    (row,) = result.bips
    # Gross and Sadowski 2002, Table 2.
    assert row.cells["kij"].model_dump() == {"value": 0.028, "origin": "databank"}
    assert row.source in {s.id for s in info.sources}


@pytest.mark.component
def test_renamed_components_keep_their_parameters():
    from idaes_studio.databank.epcsaft_package import epcsaft_model

    # These two come from different packets, whose order is not the user's order.
    keys = ["ethanol", "n_butane"]
    spec = validate_package(dict(method="epc_saft", components=keys))
    renamed = epcsaft_model(
        **{
            k: v
            for k, v in epcsaft_store.package(spec.spec, spec.bips, None).items()
            if k in ("components", "kij")
        }
    )
    native = Native(keys, 0.028)
    assert list(renamed.component_ids) == keys
    for x, phase in (([0.2, 0.8], "liquid"), ([0.6, 0.4], "vapor")):
        a = renamed.state(T=330, P=P, x=x, phase=phase)
        b = native.state(330, x, phase)
        assert a.molar_density == pytest.approx(b.molar_density, rel=1e-13)
        assert list(a.log_fugacity_coefficient) == pytest.approx(
            [b.log_fugacity_coefficient[native.order.index(i)] for i in range(2)],
            rel=1e-12,
        )
        assert a.total_enthalpy == pytest.approx(
            native.enthalpy(330, x, phase), rel=1e-9
        )


@pytest.mark.integration
@pytest.mark.solver
@pytest.mark.parametrize("name", CASES)
def test_flowsheet_reopen_and_export(name, studio_project_dir):
    keys, T, given, kij = CASES[name]
    project = studio_project_dir
    save_flowsheet_atomic(project, flowsheet(keys, T, given))
    with kernel(project) as call:
        run = initialize_and_solve(call)
        first = read(call)
        compare(first, name)
        package = call("manifest")["property_packages"][0]
        values = {k: v["value"] for k, v in call("export_values").items()}
        call("snapshot_manage", action="save", name="solved")
        call("apply_patch", expected_rev=0, ops=[
            dict(op="set_spec", target="heater.outlet.temperature[0]", value=T - 1)
        ])
        assert call("solve", pipeline="direct")["status"] == "converged"
        assert abs(read(call)["split"][0] - first["split"][0]) > 0.01
        call("snapshot_manage", action="restore", name="solved")
        assert read(call) == first
        call("apply_patch", expected_rev=1, ops=[
            dict(op="set_spec", target="heater.outlet.temperature[0]", value=T)
        ])

    # Identity: the build that ran, and only the packets that were used.
    assert run["property_engines"] == {"thermo": epcsaft_store.engine_identity()}
    provenance = package["provenance"]
    assert provenance["engine"] == epcsaft_store.engine_identity()
    assert "/" not in provenance["engine"]
    used = {RECORDS[k][0] for k in keys}
    if given is None:
        used.add("feos-gross-sadowski-2002-binary/1")
    assert {s["id"] for s in provenance["sources"]} == used
    assert all(s["title"] and len(s["fingerprint"]) == 64 for s in provenance["sources"])

    # A new kernel starts from the saved file, without any stored values.
    with kernel(project) as call:
        assert call("status")["dof"] == 0
        assert call("manifest")["property_packages"][0]["provenance"] == provenance
        # The first run's record keeps the build that produced it.
        stored = SnapshotStore(project).load_run(run["job_id"])
        assert stored.property_engines == run["property_engines"]
        # Guided applies Studio's own initialization and scaling.
        solved = call("solve", pipeline="guided")
        assert solved["status"] == "converged", solved["error"]
        assert {"recovery:unit_initialize", "recovery:scale"} <= {*solved["run"]["stages"]}
        assert solved["run"]["property_engines"] == run["property_engines"]
        again = read(call)
        compare(again, name)
        assert again["split"] == pytest.approx(first["split"], abs=1e-9)
        assert again["duty"] == pytest.approx(first["duty"], rel=1e-9)

    values = {k: v for k, v in values.items() if v is not None}
    report = export_python(project, verify=True, reference_values=values)
    assert report.verified, report.max_relative_error
    script = (project / "export_flowsheet.py").read_text()
    assert "idaes_studio" not in script and RECORDS[keys[0]][0] in script
    # The script names its parameters and must never contain their values.
    assert "segment_diameter" not in script
    code = "import runpy, sys; m = runpy.run_path(sys.argv[1])['build_model']()\n"
    code += "import json; from types import SimpleNamespace\n"
    code += "namespace = runpy.run_path(sys.argv[1]); namespace['solve'](m)\n"
    code += "import pyomo.environ as pyo; fs = m.fs\n" + READ
    code += "assert not any(k.startswith('idaes_studio') for k in sys.modules)\n"
    code += "print(json.dumps(result))"
    export = subprocess.run(
        [sys.executable, "-I", "-c", code, str(project / "export_flowsheet.py")],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert export.returncode == 0, export.stderr
    compare(json.loads(export.stdout.splitlines()[-1]), name)


@pytest.mark.integration
@pytest.mark.solver
def test_component_flow_state(studio_project_dir):
    keys, T, kij, _ = CASES["benzene_toluene"]
    save_flowsheet_atomic(studio_project_dir, flowsheet(keys, T, kij, state="FcTP"))
    with kernel(studio_project_dir) as call:
        initialize_and_solve(call)
        compare(read(call), "benzene_toluene")


@pytest.mark.integration
@pytest.mark.solver
@pytest.mark.parametrize("phase, T", [("L", (300, 340)), ("V", (400, 450))])
def test_single_phase_heater(phase, T, studio_project_dir):
    keys = ["benzene", "toluene"]
    doc = FlowsheetDocument(
        property_packages={"thermo": package(components=keys, phases=phase)},
        units=dict(source=block("Feed"), heater=block("Heater")),
        arcs=dict(s=dict(source="source.outlet", destination="heater.inlet")),
        specs=[
            *feed("source", keys, 0.4, T[0], 2),
            fix("heater.outlet.temperature[0]", T[1]),
        ],
    )
    save_flowsheet_atomic(studio_project_dir, doc)
    with kernel(studio_project_dir) as call:
        initialize_and_solve(call)
        code = """
s = fs.heater.control_volume.properties_out[0]
result = [pyo.value(fs.heater.heat_duty[0]), pyo.value(s.dens_mol_phase[s.params.phase_list.first()])]
"""
        duty, density = call("exec_kernel_python", code=code)["result"]
        checks = call("run_diagnostics", checks=["property_reference"])
    native = Native(keys, 0.0)
    x, kind = [0.4, 0.6], {"L": "liquid", "V": "vapor"}[phase]
    rise = native.enthalpy(T[1], x, kind) - native.enthalpy(T[0], x, kind)
    assert duty == pytest.approx(2 * rise, rel=1e-8)
    assert density == pytest.approx(native.state(T[1], x, kind).molar_density, rel=1e-9)
    assert {c["status"] for c in checks["report"]["property_checks"]} == {"agrees"}


@pytest.mark.integration
@pytest.mark.solver
def test_switch_method_in_place(studio_project_dir):
    """PyNumero reads its libraries once. An unregistered Engine ended the kernel."""
    keys, T, *_ = CASES["benzene_toluene"]
    doc = flowsheet(keys, T, method="peng_robinson")
    save_flowsheet_atomic(studio_project_dir, doc)
    with kernel(studio_project_dir) as call:
        assert initialize_and_solve(call)["property_engines"] == {}
        before = call("run_diagnostics", checks=["jacobian", "property_reference"])
        assert before["report"]["jacobian"]["condition_number"]
        assert before["report"]["property_checks"] == []
        assert before["report"]["warnings"][0]["message"] == "No ePC-SAFT states to check."
        assert call("manifest")["property_packages"][0]["provenance"] is None
        spec = dict(method="epc_saft", components=keys)
        patch = dict(
            op="update_property_package", name="thermo", config={"$databank": spec}
        )
        call("apply_patch", expected_rev=0, ops=[patch])
        initialize_and_solve(call)
        after = call("run_diagnostics", checks=["jacobian"])
        assert after["report"]["jacobian"]["condition_number"]
        compare(read(call), "benzene_toluene")


def _state(keys, z, T):
    """One solved state block with both phases allowed."""
    import pyomo.environ as pyo
    from idaes.core import FlowsheetBlock
    from idaes.core.solvers import get_solver
    from idaes.models.properties.modular_properties.base.generic_property import (
        GenericParameterBlock,
    )
    from idaes_studio.databank.expand import materialize_config

    m = pyo.ConcreteModel()
    m.fs = FlowsheetBlock(dynamic=False)
    m.fs.thermo = GenericParameterBlock(
        **materialize_config(dict(method="epc_saft", components=keys))
    )
    m.fs.state = m.fs.thermo.build_state_block([0], defined_state=True)
    s = m.fs.state[0]
    s.flow_mol.fix(1)
    s.temperature.fix(T)
    s.pressure.fix(P)
    for k, v in zip(keys, (z, 1 - z)):
        s.mole_frac_comp[k].fix(v)
    (row,) = epcsaft_store.check_states(m)
    assert (row["status"], row["message"]) == ("undecided", "Solve the flowsheet first.")
    m.fs.state.initialize()
    pyo.assert_optimal_termination(get_solver().solve(m))
    return m


@pytest.mark.component
@pytest.mark.solver
def test_check_reports_invented_vapor():
    # Smoothing splits this near-azeotropic liquid below its bubble point.
    (row,) = epcsaft_store.check_states(_state(["c_1_propanol", "benzene"], 0.21, 349.8))
    assert row["value"] > 0.1 and row["reference"] == 0
    assert row["status"] == "differs" and "one liquid phase" in row["message"]


@pytest.mark.component
@pytest.mark.solver
def test_check_reports_hidden_second_liquid():
    rows = epcsaft_store.check_states(_state(["c_1_pentanol", "water"], 0.5, 365))
    row = next(r for r in rows if r["quantity"] == "Liquid phases")
    assert (row["value"], row["reference"], row["status"]) == (1, 2, "differs")


@pytest.mark.component
def test_copies_share_the_engine_model():
    from idaes_studio.kernel.builder import build_model

    keys, T, kij, _ = CASES["benzene_toluene"]
    model = build_model(flowsheet(keys, T, kij), ".")
    copy = model.clone()
    engine = epcsaft_store._engine_model(model.fs.flash.control_volume.properties_out[0])
    state = copy.fs.flash.control_volume.properties_out[0]
    assert engine is not None and epcsaft_store._engine_model(state) is engine
    assert state.temperature is not model.fs.flash.control_volume.properties_out[0].temperature


@pytest.mark.integration
@pytest.mark.solver
def test_failure_names_the_missing_phase(studio_project_dir):
    keys = ["methane", "propane"]
    bounds = dict(temperature=[100, 180, 400], pressure=[5e4, 3e6, 1e7])
    doc = FlowsheetDocument(
        property_packages={"thermo": package(components=keys, bounds=bounds)},
        units=dict(source=block("Feed")),
        specs=[
            s if "pressure" not in s["target"] else fix(s["target"], 3e6)
            for s in feed("source", keys, 0.5, 300, 1)
        ],
    )
    save_flowsheet_atomic(studio_project_dir, doc)
    with kernel(studio_project_dir) as call:
        result = call("initialize")
    assert result["status"] == "failed"
    message = result["error"]["message"]
    assert message.startswith("The Engine found no distinct vapor at ")
    assert "3000000 Pa" in message and result["error"]["details"]["solver"]


@pytest.mark.integration
@pytest.mark.solver
def test_routes_and_tools(studio_project_dir):
    from idaes_studio.tests.mcp.test_mcp_and_chat import _client, _live

    init_project(studio_project_dir)
    keys, T, *_ = CASES["propanol_benzene"]
    doc = flowsheet(keys, T)

    async def exercise():
        async with (
            _live(studio_project_dir) as (app, api),
            _client(app.state.server_info["mcp_url"], studio_project_dir) as client,
        ):

            async def tool(name, **args):
                return (await client.call_tool(name, args)).structured_content

            async def post(path, **body):
                response = await api.post("/api/" + path, json=body)
                assert response.status_code == 200, response.text
                return response.json()

            info = (await api.get("/api/databank/info")).json()
            assert next(m for m in info["methods"] if m["id"] == "epc_saft")["selectable"]
            spec = dict(method="epc_saft", components=keys)
            checked = await tool("databank_validate_package", spec=spec)
            assert checked == {
                **(await post("databank/validate", spec=spec)),
                "op": checked["op"],
            }
            ops = [checked["op"]]
            for name, unit in doc.units.items():
                ops.append(dict(op="add_unit", name=name, **unit.model_dump()))
            for name, arc in doc.arcs.items():
                ops.append(dict(op="add_arc", name=name, **arc.model_dump()))
            ops.extend(s.model_dump() for s in doc.specs)
            patched = await tool("apply_flowsheet_patch", expected_rev=0, ops=ops)
            assert patched["dof_after"] == 0, patched
            assert (await post("initialize"))["status"] == "converged"
            solved = await tool("solve_flowsheet", pipeline="direct")
            assert solved["status"] == "converged"
            identity = epcsaft_store.engine_identity()
            assert solved["run"]["property_engines"] == {"thermo": identity}
            manifest = (await api.get("/api/manifest")).json()
            assert manifest["property_packages"][0]["provenance"]["engine"] == identity
            checks = ["property_reference"]
            a = await tool("run_diagnostics", checks=checks)
            b = await post("diagnostics", checks=checks)
            assert a["report"]["property_checks"] == b["report"]["property_checks"]
            rows = b["report"]["property_checks"]
            assert {r["status"] for r in rows} == {"agrees"}
            flash = [r for r in rows if "flash.control_volume.properties_out" in r["state"]]
            assert flash[1]["quantity"] == "Vapor mole fraction of 1-propanol"
            assert len(flash) == 5 and flash[0]["reference"] == pytest.approx(
                Native(keys, 0.02).flash(T)[0], abs=1e-7
            )

    asyncio.run(exercise())
