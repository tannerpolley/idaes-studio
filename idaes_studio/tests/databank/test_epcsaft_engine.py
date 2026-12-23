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
from itertools import combinations

import pytest

from idaes_studio.adapters.snapshots import SnapshotStore
from idaes_studio.contracts.mcp_io import SolveRunRecord
from idaes_studio.databank import epcsaft_store, store, validate_package
from idaes_studio.databank.contracts import PackageSpec
from idaes_studio.databank.expand import default_bounds
from idaes_studio.kernel.ipc import KernelClient
from idaes_studio.server.service import _solve_facts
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
        kind = epcsaft.Pure if len(keys) == 1 else epcsaft.Mixture
        self.model = kind(
            epcsaft.Parameters.from_packets(
                epcsaft.installed_packet_root(),
                list(selection.items()),
                k_ij={pair: kij for pair in combinations(labels.values(), 2)},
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
        n = len(self.keys)
        back = [self.order.index(i) for i in range(n)]
        return result.amounts[1], [x[i] for i in back], [x[n + i] for i in back]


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
def test_default_bounds_are_ordered():
    pages = (store.search(limit=200, offset=k).items for k in (0, 200))
    keys = [c.id for page in pages for c in page if c.epc_saft_data]
    for pair in combinations(keys, 2):
        low, nominal, high = default_bounds(
            PackageSpec(method="epc_saft", components=list(pair))
        ).temperature
        assert low <= nominal <= high and low < high, pair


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
def test_example_solves_by_default(tmp_path, monkeypatch):
    """The gallery project through the default action and the export."""
    from idaes_studio.examples import cache, catalog

    monkeypatch.setenv("IDAES_STUDIO_EXAMPLE_CACHE", str(tmp_path / "cache"))
    recipe = next(r for r in catalog.available() if r.id == "epcsaft_flash")
    project = tmp_path / "project"
    catalog.stage(recipe, project)
    # Match the unit names that the shared reader uses.
    names = dict(FEED_1="f1", FEED_2="f2", MIXER="mixer", HEATER="heater", FLASH="flash")
    code = READ
    for name, short in names.items():
        code = code.replace(f"fs.{short}.", f"fs.{name}.")
    with kernel(project) as call:
        solved = call("solve")
        assert solved["status"] == "converged", solved["error"]
        assert "initialize" in solved["run"]["stages"]
        compare(call("exec_kernel_python", code=code)["result"], "propanol_benzene")
        rows = call("run_diagnostics", checks=["property_reference"])["report"]
        assert {r["status"] for r in rows["property_checks"]} == {"agrees"}
    meta = cache.build_entry(recipe)
    assert meta["termination"] == "optimal" and meta["thermodynamics"] == ["ePC-SAFT"]
    # A build with the same version number is not the same Engine.
    assert cache.metadata(recipe) == meta
    monkeypatch.setattr(epcsaft_store, "engine_identity", lambda: "epcsaft 0.2.2")
    assert cache.metadata(recipe) is None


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
        assert before["report"]["warnings"][0]["message"] .startswith(
            "No equipment uses an ePC-SAFT package yet."
        )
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


def benzene_heater(T, *specs):
    keys = ["benzene"]
    return FlowsheetDocument(
        property_packages={"thermo": package(components=keys, phases="V")},
        units=dict(source=block("Feed"), heater=block("Heater")),
        arcs=dict(s=dict(source="source.outlet", destination="heater.inlet")),
        specs=[
            fix("source.outlet.temperature[0]", T),
            fix("source.outlet.pressure[0]", P),
            fix("source.outlet.flow_mol[0]", 1),
            fix("source.outlet.mole_frac_comp[0,benzene]", 1),
            *specs,
        ],
    )


def raise_limit(T):
    return dict(op="set_bounds", target="heater.outlet.temperature[0]", lb=50, ub=T)


OUT_OF_RANGE = (
    "The heat capacity data of Benzene apply from 50 to 1000 K. %s. "
    "Change the stream temperature."
)
AT_1050 = OUT_OF_RANGE % "fs.heater.control_volume.properties_out[0.0] is at 1050 K"
PATHS = ("initialize", "direct", "auto", "guided")


def run_path(call, path, **options):
    if path == "initialize":
        return call("initialize")
    return call("solve", pipeline=path, **options)


@pytest.mark.integration
@pytest.mark.solver
@pytest.mark.parametrize("path", PATHS)
def test_unavailable_property_never_converges(path, studio_project_dir):
    """Ipopt takes the enthalpy that fails at 1050 K as zero and reports success."""
    spec = "heater.outlet.temperature[0]"
    doc = benzene_heater(400, raise_limit(1500), fix(spec, 1050))
    save_flowsheet_atomic(studio_project_dir, doc)
    with kernel(studio_project_dir) as call:
        result = run_path(call, path)
        assert result["status"] == "failed"
        assert result["error"]["message"] == AT_1050
        if path != "initialize":
            facts = _solve_facts(SolveRunRecord.model_validate(result["run"]))
            # Ipopt's success is not the outcome of the run. In Guided, Ipopt stops
            # with an error, and only Guided saves the final iterate.
            assert facts["termination_condition"] == (
                "error" if path == "guided" else "propertyEvaluationError"
            )
            assert facts["iterate_recovered"] == (path == "guided")
        duty = "result = fs.heater.heat_duty[0].value"
        # The value before the run, not the energy balance without its outlet.
        assert call("exec_kernel_python", code=duty)["result"] == 0
        # A Jacobian evaluated here would end the kernel.
        report = call("run_diagnostics", checks=["numerical", "jacobian"])["report"]
        assert {w["message"] for w in report["warnings"]} == {AT_1050}
        # The last temperature with data solves.
        call("apply_patch", expected_rev=0, ops=[dict(op="set_spec", target=spec, value=1000)])
        result = run_path(call, path)
        assert result["status"] == "converged", result["error"]
        solved = call("exec_kernel_python", code=duty)["result"]
    native = Native(["benzene"], None)
    rise = native.enthalpy(1000, [1], "vapor") - native.enthalpy(400, [1], "vapor")
    assert solved == pytest.approx(rise, rel=1e-8)


@pytest.mark.integration
@pytest.mark.solver
def test_export_refuses_unavailable_property(studio_project_dir):
    """Linear presolve turns the failed call into a constant, and Ipopt succeeds."""
    outlet = "heater.outlet.temperature[0]"
    doc = benzene_heater(400, raise_limit(1500), fix(outlet, 900))
    save_flowsheet_atomic(studio_project_dir, doc)
    export_python(studio_project_dir)
    code = f"""
import runpy, sys
script = runpy.run_path(sys.argv[1])
solve = script["solve"]
class Presolve(script["Ipopt"]):
    def solve(self, m):
        self.config.writer_config.linear_presolve = True
        return super().solve(m)
solve.__globals__["Ipopt"] = Presolve
m = script["build_model"]()
solve(m)
print("EDITED")
m.fs.{outlet}.fix(1050)
solve(m)
"""
    export = subprocess.run(
        [sys.executable, "-c", code, str(studio_project_dir / "export_flowsheet.py")],
        capture_output=True,
        text=True,
        timeout=120,
    )
    before, after = export.stdout.split("EDITED")
    assert "control_volume.heat[0.0]" in before
    assert "control_volume.heat[0.0]" not in after and export.returncode
    assert "cannot evaluate this solution" in export.stderr


@pytest.mark.integration
@pytest.mark.solver
@pytest.mark.parametrize("path", PATHS)
def test_failure_at_the_heat_capacity_limit(path, studio_project_dir):
    """The duty needs more than 1000 K, so the solver stops at the bound."""
    doc = benzene_heater(950, fix("heater.heat_duty[0]", 50000))
    save_flowsheet_atomic(studio_project_dir, doc)
    with kernel(studio_project_dir) as call:
        result = run_path(call, path)
    assert result["status"] in ("failed", "infeasible")
    # The solver's trial temperatures are not the one that the duty needs.
    assert result["error"]["message"] == OUT_OF_RANGE % (
        "A stream temperature left this range"
    )


@pytest.mark.integration
@pytest.mark.solver
def test_recovered_property_failure_is_not_blamed(studio_project_dir):
    doc = benzene_heater(400, raise_limit(1500), fix("heater.heat_duty[0]", 102000))
    save_flowsheet_atomic(studio_project_dir, doc)
    start = "fs.heater.outlet.temperature[0].set_value(120)"
    logs = studio_project_dir / ".idaes-studio" / "jobs"
    with kernel(studio_project_dir) as call:
        for options, status in (({"max_iter": 2}, "failed"), ({}, "converged")):
            call("exec_kernel_python", code=start, commit_mode="keep")
            result = run_path(call, "direct", options=options)
            log = (logs / result["job_id"] / "ipopt.log").read_text()
            assert "OutsideInterval" in log
            assert result["status"] == status and result["error"] is None


def edits(T, pressure):
    return [dict(op="set_spec", target="heater.outlet.temperature[0]", value=T)] + [
        dict(op="set_spec", target=f"{f}.outlet.pressure[0]", value=pressure)
        for f in ("f1", "f2")
    ]


@pytest.mark.integration
@pytest.mark.solver
@pytest.mark.parametrize(
    "name, T, pressure",
    [
        ("propanol_benzene", 353, 3e5),
        ("propanol_benzene", 400, 5e5),
        ("benzene_toluene", 368, 3e5),
    ],
)
def test_one_run_after_the_vapor_disappears(name, T, pressure, studio_project_dir):
    keys, start, given, kij = CASES[name]
    save_flowsheet_atomic(studio_project_dir, flowsheet(keys, start, given))
    with kernel(studio_project_dir) as call:
        assert call("solve", pipeline="auto")["status"] == "converged"
        call("apply_patch", expected_rev=0, ops=edits(T, pressure))
        result = call("solve", pipeline="auto")
        assert result["status"] == "converged", result["error"]
        code = READ + """
mixer, heater = fs.mixer, fs.heater.control_volume
result["vapor"] = [
    v(s.phase_frac["Vap"])
    for s in (mixer.a_state[0], mixer.b_state[0], heater.properties_out[0], out)
]
duty = v(fs.heater.heat_duty[0])
result["energy"] = [
    (energy(mixer.a_state[0]) + energy(mixer.b_state[0]) - energy(mixer.mixed_state[0]))
    / duty,
    (energy(heater.properties_in[0]) + duty - energy(heater.properties_out[0])) / duty,
]
"""
        result = call("exec_kernel_python", code=code)["result"]
        rows = call("run_diagnostics", checks=["property_reference"])["report"]
        assert {r["status"] for r in rows["property_checks"]} == {"agrees"}
    assert result["material"] == pytest.approx([0, 0], abs=1e-9)
    assert result["energy"] == pytest.approx([0, 0], abs=1e-8)
    # The smoothed equilibrium leaves a little vapor in a liquid. The mixer inlets and
    # the heater outlet, which set the duty, may contain this fraction. The duty may be
    # off by what evaporating it takes. At 1 kPa a vapor of that composition exists.
    limit = 2e-5
    assert max(result["vapor"]) < limit
    native, expected, tolerance = Native(keys, kij), 0, 0
    streams = [(-0.5, Ti, x) for x, Ti in FEEDS] + [(1, T, 0.5)]
    for flow, Ti, x in streams:
        liquid = native.enthalpy(Ti, (x, 1 - x), "liquid", pressure)
        evaporation = native.enthalpy(Ti, (x, 1 - x), "vapor", 1e3) - liquid
        expected += flow * liquid
        tolerance += abs(flow) * limit * evaporation
    print(name, T, pressure, result["vapor"], result["duty"], expected, tolerance)
    assert result["duty"] == pytest.approx(expected, abs=tolerance)
    export_python(studio_project_dir)
    export = subprocess.run(
        [sys.executable, str(studio_project_dir / "export_flowsheet.py")],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert not export.returncode, export.stderr
    name = "fs.heater.control_volume.heat[0.0] "
    line = next(x for x in export.stdout.splitlines() if x.startswith(name))
    duty = float(line.removeprefix(name))
    assert duty == pytest.approx(expected, abs=tolerance)


@pytest.mark.integration
@pytest.mark.solver
def test_second_start_after_a_bad_one(studio_project_dir):
    keys, T, given, kij = CASES["propanol_benzene"]
    save_flowsheet_atomic(studio_project_dir, flowsheet(keys, T, given))
    # The heat capacities end above 120 K.
    code = "for b in fs.component_data_objects(pyo.Block):\n"
    code += "    if b.component('temperature_bubble') is not None:\n"
    code += "        b.temperature_bubble['Vap', 'Liq'].set_value(120)\n"
    with kernel(studio_project_dir) as call:
        assert call("solve")["status"] == "converged"
        call("exec_kernel_python", code=code, commit_mode="keep")
        result = call("solve")
        assert result["status"] == "converged", result["error"]
        assert result["run"]["stages"].count("reinitialize") == 1
        result = read(call)
    # This test is about the second start, so it uses the limit for smoothing. The
    # tighter limit in compare() is below the solver tolerance: with IDAES 2.15, accepted
    # residuals of 3e-10 mol/s in the mixer balances change the vapor fraction by 1.4e-9.
    native = Native(keys, kij)
    vapor, x, y = native.flash(T, result["P"])
    duty = vapor * native.enthalpy(T, y, "vapor", result["P"])
    duty += (1 - vapor) * native.enthalpy(T, x, "liquid", result["P"])
    duty -= sum(0.5 * native.enthalpy(Ti, [z, 1 - z], "liquid") for z, Ti in FEEDS)
    assert result["split"] == pytest.approx([vapor, *x, *y], abs=5e-6)
    assert result["duty"] == pytest.approx(duty, rel=5e-6)


@pytest.mark.integration
@pytest.mark.solver
def test_first_run_far_from_the_nominal_state(studio_project_dir):
    """At the nominal 1 bar this heater outlet would boil. At 3 bar it is a liquid."""
    keys, T, given, kij = CASES["benzene_toluene"]
    doc = flowsheet(keys, T, given)
    for spec in doc.specs:
        if spec.target.endswith("pressure[0]"):
            spec.value = 3e5
    save_flowsheet_atomic(studio_project_dir, doc)
    with kernel(studio_project_dir) as call:
        solved = call("solve")
        assert solved["status"] == "converged", solved["error"]
        assert "reinitialize" not in solved["run"]["stages"]
        duty = read(call)["duty"]
    native = Native(keys, kij)
    expected = native.enthalpy(T, (0.5, 0.5), "liquid", 3e5) - sum(
        0.5 * native.enthalpy(Ti, (x, 1 - x), "liquid", 3e5) for x, Ti in FEEDS
    )
    assert duty == pytest.approx(expected, rel=5e-6)


@pytest.mark.integration
@pytest.mark.solver
def test_feed_near_an_azeotrope(studio_project_dir):
    """At 3 bar the second feed boils within 0.019 K. Every route must find the liquid.

    SmoothVLE puts a liquid feed at Teq = Tb + eps_1**2 / (4 * (Tb - T))
    - eps_2**2 / (4 * (Td - Tb)). It has a solution only if this is at least Tb.
    """
    keys, T, given, kij = CASES["propanol_benzene"]
    pressure = 3e5
    save_flowsheet_atomic(studio_project_dir, flowsheet(keys, T, given))
    code = READ + """
s, pair = fs.mixer.b_state[0], ("Vap", "Liq")
result["feed"] = [v(s.temperature), v(s.temperature_bubble[pair]), v(s.temperature_dew[pair])]
result["eps"] = [v(s.eps_1_Vap_Liq), v(s.eps_2_Vap_Liq)]
"""
    routes = {}
    with kernel(studio_project_dir) as call:
        assert call("solve")["status"] == "converged"
        call("apply_patch", expected_rev=0, ops=edits(T, pressure))
        assert call("solve")["status"] == "converged"
        routes["run"] = call("exec_kernel_python", code=code)["result"]
    with kernel(studio_project_dir) as call:
        assert call("solve")["status"] == "converged"
        routes["reopened"] = call("exec_kernel_python", code=code)["result"]
    export_python(studio_project_dir)
    script = "import json, runpy, sys; script = runpy.run_path(sys.argv[1])\n"
    script += "m = script['build_model'](); script['solve'](m)\n"
    script += "import pyomo.environ as pyo; fs = m.fs\n" + code
    script += "print(json.dumps(result))"
    export = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            script,
            str(studio_project_dir / "export_flowsheet.py"),
        ],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert not export.returncode, export.stderr
    routes["export"] = json.loads(export.stdout.splitlines()[-1])

    native = Native(keys, kij)
    expected = native.enthalpy(T, (0.5, 0.5), "liquid", pressure) - sum(
        0.5 * native.enthalpy(Ti, (x, 1 - x), "liquid", pressure) for x, Ti in FEEDS
    )
    (x, Ti), step = FEEDS[1], 1e-5
    for route, result in routes.items():
        feed_T, bubble, dew = result["feed"]
        eps_1, eps_2 = result["eps"]
        rise = eps_1**2 / (4 * (bubble - feed_T))
        fall = eps_2**2 / (4 * (dew - bubble))
        assert rise >= fall, f"{route}: the smoothed equations have no solution"
        # Limit: the vapor that this rise makes and the heat it takes, 0.011 W, and as
        # much again for where IPOPT stops. The values of IDAES give up to 7.7 W.
        slope = native.flash(bubble + step, pressure, (x, 1 - x))[0] / step
        liquid = native.enthalpy(Ti, (x, 1 - x), "liquid", pressure)
        evaporation = native.enthalpy(Ti, (x, 1 - x), "vapor", 1e3) - liquid
        smoothing = 0.5 * slope * rise * evaporation
        print(route, result["duty"], expected, result["duty"] - expected, smoothing)
        assert result["duty"] == pytest.approx(expected, abs=2 * smoothing)


@pytest.mark.integration
@pytest.mark.solver
@pytest.mark.parametrize("pipeline", ["auto", "guided"])
def test_vapor_factors_in_a_liquid(pipeline, studio_project_dir):
    """A factor near 1/V makes the barrier push the vapor fraction V away from zero."""
    keys, _, given, _ = CASES["propanol_benzene"]
    doc = flowsheet(keys, 340, given).model_dump()
    chosen = "fs.mixer.b_state[0].phase_frac[Vap]"
    doc["specs"].append(dict(op="scale_spec", target=chosen, factor=1e6))
    save_flowsheet_atomic(studio_project_dir, FlowsheetDocument.model_validate(doc))
    code = f"""
from idaes.core.scaling import get_scaling_factor as factor
rest = [v for v in m.component_data_objects(pyo.Var) if v is not m.find_component("{chosen}")]
result = [factor(m.find_component("{chosen}")), max(factor(v) or 0 for v in rest)]
result.append(factor(fs.heater.control_volume.properties_out[0].phase_fraction_constraint["Vap"]))
"""
    with kernel(studio_project_dir) as call:
        solved = call("solve", pipeline=pipeline)
        assert solved["status"] == "converged", solved["error"]
        user, largest, equation = call("exec_kernel_python", code=code)["result"]
    assert user == 1e6 and largest == 1e4
    # The error that the solver accepts in this equation must stay as small as before.
    assert equation == 1e7


@pytest.mark.integration
@pytest.mark.solver
@pytest.mark.parametrize("trace", ["n_butane", "c_1_propanol"])
def test_trace_compound(trace, studio_project_dir):
    """Scaling must not hide an error in the balance or equilibrium of a trace."""
    z, keys = 1e-9, ["benzene", "toluene", trace]
    doc = flowsheet(keys[:2], 368, 0).model_dump()
    config = doc["property_packages"]["thermo"]["config"]["$databank"]
    config["components"] = keys
    config["bips"] = [dict(pair=[*pair], kij=0) for pair in combinations(keys, 2)]
    for spec in doc["specs"]:
        if "mole_frac_comp" in spec["target"]:
            spec["value"] *= 1 - z
    doc["specs"] += [
        fix(f"{f}.outlet.mole_frac_comp[0,{trace}]", z) for f in ("f1", "f2")
    ]
    save_flowsheet_atomic(studio_project_dir, FlowsheetDocument.model_validate(doc))
    native = Native(keys, 0.0)
    feed = [0.5 * (1 - z), 0.5 * (1 - z), z]
    with kernel(studio_project_dir) as call:
        # IDAES cannot initialize the trace from its own starting values.
        for pipeline, T in (("guided", 368), ("auto", 369), ("auto", 368)):
            edit = dict(op="set_spec", target="heater.outlet.temperature[0]", value=T)
            call("apply_patch", expected_rev=call("status")["rev"], ops=[edit])
            solved = call("solve", pipeline=pipeline)
            assert solved["status"] == "converged", solved["error"]
            result = read(call)
            vapor, x, y = native.flash(result["Teq"], result["P"], feed)
            assert result["split"] == pytest.approx([vapor, *x, *y], rel=1e-7, abs=0)
            assert [b / f for b, f in zip(result["material"], feed)] == pytest.approx(
                [0, 0, 0], abs=1e-8
            )
            assert abs(result["energy"]) < 1e-8


@pytest.mark.integration
@pytest.mark.solver
def test_message_has_no_values_of_the_last_solution(studio_project_dir):
    keys, start, *_ = CASES["propanol_benzene"]
    save_flowsheet_atomic(studio_project_dir, flowsheet(keys, start))
    with kernel(studio_project_dir) as call:
        assert call("solve", pipeline="auto")["status"] == "converged"
        solved = call("export_values")
        call("apply_patch", expected_rev=0, ops=edits(534, 6e6))
        result = call("solve", pipeline="auto")
        assert result["status"] == "failed"
        assert "no distinct liquid at 546.59 K and 6000000 Pa" in result["error"]["message"]
        call("apply_patch", expected_rev=1, ops=edits(534, 3e5))
        message = call("solve", pipeline="direct")["error"]["message"]
        assert "no distinct liquid when solving from the last solution" in message
        # Both failures keep the values of the last solution.
        kept = call("export_values")
        name = "fs.flash.control_volume.heat[0.0]"
        assert kept[name]["value"] == solved[name]["value"]
        # The feed itself has no vapor, so another start cannot help.
        call("apply_patch", expected_rev=2, ops=edits(start, 1e6))
        result = call("solve", pipeline="auto")
        assert "no distinct vapor at 310.00 K and 1000000 Pa" in result["error"]["message"]
        assert "reinitialize" not in result["run"]["stages"]


@pytest.mark.integration
@pytest.mark.solver
def test_liquid_package_under_pressure(studio_project_dir):
    """The state that a package with both phases refuses above."""
    keys, *_ = CASES["propanol_benzene"]
    specs = [
        s if "pressure" not in s["target"] else fix(s["target"], 1e6)
        for s in feed("source", keys, 0.7, 310, 1)
    ]
    doc = FlowsheetDocument(
        property_packages={"thermo": package(components=keys, phases="L")},
        units=dict(source=block("Feed"), heater=block("Heater")),
        arcs=dict(s=dict(source="source.outlet", destination="heater.inlet")),
        specs=[*specs, fix("heater.outlet.temperature[0]", 353)],
    )
    save_flowsheet_atomic(studio_project_dir, doc)
    with kernel(studio_project_dir) as call:
        result = call("solve", pipeline="auto")
        assert result["status"] == "converged", result["error"]
        code = "result = fs.heater.heat_duty[0].value"
        duty = call("exec_kernel_python", code=code)["result"]
    native = Native(keys, 0.02)
    expected = native.enthalpy(353, (0.7, 0.3), "liquid", 1e6) - native.enthalpy(
        310, (0.7, 0.3), "liquid", 1e6
    )
    assert duty == pytest.approx(expected, rel=1e-8)


def _state(keys, z, T, phases="VL", eps=None):
    """One solved state block with both phases allowed, optionally with other smoothing."""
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
        **materialize_config(
            dict(method="epc_saft", components=keys, phases=phases)
        )
    )
    m.fs.state = m.fs.thermo.build_state_block([0], defined_state=True)
    s = m.fs.state[0]
    if eps:
        s.eps_1_Vap_Liq.set_value(eps[0])
        s.eps_2_Vap_Liq.set_value(eps[1])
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


@pytest.mark.integration
@pytest.mark.solver
def test_check_needs_a_solved_flowsheet(studio_project_dir):
    """Each state can satisfy its own equations while the flowsheet does not."""

    def statuses(call):
        report = call("run_diagnostics", checks=["property_reference"])["report"]
        rows = report["property_checks"]
        return {(r["status"], r["message"]) for r in rows}

    unsolved = {("undecided", "Solve the flowsheet first.")}
    keys, T, kij, _ = CASES["benzene_toluene"]
    save_flowsheet_atomic(studio_project_dir, flowsheet(keys, T, kij))
    with kernel(studio_project_dir) as call:
        assert statuses(call) == unsolved
        initialize_and_solve(call)
        assert statuses(call) == {("agrees", None)}
        edit = dict(op="set_spec", target="heater.outlet.temperature[0]", value=340)
        call("apply_patch", expected_rev=0, ops=[edit])
        assert statuses(call) == unsolved
    doc = benzene_heater(400, fix("heater.outlet.temperature[0]", 450))
    save_flowsheet_atomic(studio_project_dir, doc)
    with kernel(studio_project_dir) as call:
        assert statuses(call) == unsolved


@pytest.mark.component
@pytest.mark.solver
def test_check_counts_the_modeled_liquids():
    m = _state(["c_1_pentanol", "water"], 0.5, 365, phases="V")
    row = next(
        r for r in epcsaft_store.check_states(m) if r["quantity"] == "Liquid phases"
    )
    assert (row["value"], row["reference"], row["status"]) == (0, 2, "differs")


@pytest.mark.component
@pytest.mark.solver
def test_check_reports_invented_vapor():
    # The smoothing of IDAES splits this near-azeotropic liquid below its bubble point.
    state = _state(["c_1_propanol", "benzene"], 0.21, 349.8, eps=(0.01, 0.0005))
    (row,) = epcsaft_store.check_states(state)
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
