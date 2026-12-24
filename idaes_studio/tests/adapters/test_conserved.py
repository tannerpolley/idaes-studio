"""Solid branches of conserved-equilibrium states.

The stand-in package needs no Engine. Its state holds a solid when flow is above
one, on a row that a solver cannot question. The last test uses the real Engine.
"""

import importlib
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
from types import ModuleType, SimpleNamespace

import pytest

pytest.importorskip("idaes")
from pyomo.environ import (
    Block,
    ConcreteModel,
    Constraint,
    Objective,
    TerminationCondition,
    Var,
)

from idaes.core import (
    FlowsheetBlock,
    ProcessBlockData,
    UnitModelBlockData,
    declare_process_block_class,
)
from idaes_studio.adapters import pipeline
from idaes_studio.adapters.conserved import branch_error, run_initializer
from idaes_studio.adapters.pipeline import initialize_flowsheet, run_solve_pipeline
from idaes_studio.contracts.kernel_msgs import KernelRequest
from idaes_studio.kernel.session import KernelSession
from idaes_studio.kernel.solver_runtime import SolverRuntime
from idaes_studio.recovery.contracts import RecoveryPlan
from idaes_studio.recovery.initialization import initialize_units
from idaes_studio.workspace import FlowsheetDocument, save_flowsheet_atomic


class SaturationBranchError(RuntimeError):
    pass


@declare_process_block_class("ConservedState")
class ConservedEquilibriumStateData(ProcessBlockData):
    def build(self):
        super().build()
        # The real package switches a block, an indexed row and an indexed element.
        self.flow = Var(initialize=2)
        self.amount = Var(["Liq", "Sol"], initialize=1)
        self.density = Var(initialize=5)
        self.equilibrium = Block()
        self.equilibrium.solid = Constraint(expr=self.amount["Sol"] == self.flow - 1)
        self.equilibrium.liquid = Constraint(expr=self.amount["Liq"] == 1)
        self.liquid_feed = Constraint(
            ["Liq"], rule=lambda b, j: self.amount[j] == self.flow
        )
        self.liquid_feed.deactivate()

    @property
    def solid(self):
        return self.amount["Sol"]

    @property
    def precipitating(self):
        assert self.equilibrium.active != self.liquid_feed["Liq"].active
        assert self.equilibrium.active != self.solid.fixed
        return self.equilibrium.active

    def define_state_vars(self):
        return {"flow": self.flow}

    def choose(self):
        self.density.set_value(57)
        if self.flow.value > 1:
            self.equilibrium.activate()
            self.liquid_feed.deactivate()
            self.solid.unfix()
            self.solid.set_value(self.flow.value - 1)
        else:
            self.equilibrium.deactivate()
            self.liquid_feed.activate()
            self.solid.fix(0)


def check_saturation_branch(m):
    for b in m.component_data_objects(Block, active=True):
        if isinstance(b, ConservedEquilibriumStateData):
            if (b.flow.value > 1) != b.precipitating:
                raise SaturationBranchError(f"{b.name}: index {b.flow.value:g}.")


class Refuses:
    """A standard initializer. It cannot switch the branch."""

    def __init__(self, **options):
        self.options = options

    def initialize(self, unit):
        unit.runs.append(self.options)
        check_saturation_branch(unit)


@declare_process_block_class("Tank")
class TankData(UnitModelBlockData):
    default_initializer = Refuses

    def build(self):
        super().build()
        self.runs = []
        self.state = ConservedState()
        self.level = Var(initialize=5)
        self.level.fix()
        self.demand = Var(initialize=3)
        self.supply = Constraint(expr=self.demand == self.state.flow)

    def initialize(self, **kwargs):
        # Some IDAES units leave a specification changed or an extra variable fixed.
        self.level.unfix()
        self.level.set_value(9)
        self.demand.fix()
        self.state.choose()
        if self.state.flow.value < 0:
            raise ValueError("negative flow")


@pytest.fixture
def package(monkeypatch):
    names = ("epcsaft_pse", "epcsaft_pse.properties")
    try:
        # Other code can remember for the whole process that an import failed.
        package, properties = map(importlib.import_module, names)
    except ImportError:
        package, properties = modules = [ModuleType(name) for name in names]
        for name, module in zip(names, modules):
            monkeypatch.setitem(sys.modules, name, module)
    for module, item in (
        (package, SaturationBranchError),
        (package, check_saturation_branch),
        (properties, ConservedEquilibriumStateData),
    ):
        monkeypatch.setattr(module, item.__name__, item, raising=False)
    return package


def tank(flow):
    m = ConcreteModel()
    m.fs = FlowsheetBlock(dynamic=False)
    m.fs.tank = Tank()
    m.fs.tank.state.flow.fix(flow)
    m.fs.tank.state.density.fix(42)
    return m


def plant():
    m = tank(4)
    m.fs.F1, m.fs.F2 = Tank(), Tank()
    m.fs.del_component("tank")
    return m


@pytest.fixture
def runtime(tmp_path):
    if not shutil.which("ipopt"):
        pytest.skip("Requires IPOPT")
    return SolverRuntime(tmp_path)


@pytest.mark.integration
def test_solver_success_on_a_stale_branch_is_a_failed_run(package, runtime):
    m = tank(0.5)
    state = m.fs.tank.state
    state.choose()
    good = run_solve_pipeline(m, runtime, pipeline="direct")
    assert good.status == "converged" and good.error is None and state.solid.value == 0

    state.flow.fix(4)
    stale = run_solve_pipeline(m, runtime, pipeline="direct")
    # Ipopt's own result stays in the record and its solution in the model.
    assert stale.status == "failed" and stale.iterate_recovered
    assert stale.termination_condition == "convergenceCriteriaSatisfied"
    assert "fs.tank.state: index 4" in stale.error.message
    assert "Initialize the flowsheet" in stale.error.message
    assert m.fs.tank.demand.value == pytest.approx(4)
    assert state.flow.fixed and state.flow.value == 4 and state.solid.value == 0

    # A later failure is not blamed on the branch, nor one after it in the same job.
    assert runtime.solve(m, operation=lambda rt: "failed").error is None

    def then_infeasible(rt):
        assert rt.primary(m) == "failed"
        m.fs.tank.demand.setub(3)
        rt.primary(m)
        return "failed"

    later = runtime.solve(m, operation=then_infeasible)
    assert later.error is None and not later.iterate_recovered

    def then_cancelled(rt):
        m.fs.tank.demand.setub(None)
        assert rt.primary(m) == "failed"
        rt.cancel_file.touch()
        return "failed"

    # Cancelling restores the values from before the job.
    cancelled = runtime.solve(m, operation=then_cancelled)
    assert cancelled.status == "cancelled" and not cancelled.iterate_recovered


@pytest.mark.integration
def test_other_routes_are_checked_and_restored(package, runtime):
    """Initializers and continuation solve without the runtime's primary solve."""
    m = tank(0.5)
    state = m.fs.tank.state
    state.choose()

    def route(rt):
        state.flow.fix(4)
        return "converged"

    run = runtime.solve(m, operation=route)
    assert run.status == "failed" and "fs.tank.state: index 4" in run.error.message
    assert state.flow.value == 0.5 and state.flow.fixed


@pytest.mark.integration
def test_a_failed_continuation_is_not_blamed_on_the_branch(
    package, runtime, monkeypatch
):
    monkeypatch.setattr(
        pipeline,
        "continue_solution",
        lambda *args: (TerminationCondition.maxIterations, 0.4, 3),
    )
    m = tank(0.5)
    m.fs.tank.state.choose()
    settings = dict(variables=["fs.tank.state.flow"], targets=[4])
    run = run_solve_pipeline(m, runtime, pipeline="direct", homotopy=settings)
    assert run.status == "failed" and run.termination_condition == "maxIterations"
    assert run.error is None and not run.iterate_recovered


@pytest.mark.integration
@pytest.mark.parametrize("epsilons", [[0.7, 4], [4, 0.7]])
def test_sweep_reports_its_stale_point_and_saves_no_snapshot(
    package, runtime, epsilons
):
    m = tank(0.5)
    m.fs.tank.state.choose()
    m.objective = Objective(expr=m.fs.tank.demand)
    run = run_solve_pipeline(
        m,
        runtime,
        mode="optimize",
        sweep=dict(parameter="fs.tank.state.flow", epsilons=epsilons),
        initialize=False,
        pipeline="direct",
    )
    below, above = sorted(run.pareto, key=lambda point: point.epsilon)
    assert (below.status, above.status) == ("converged", "failed")
    assert "index 4" in above.error.message and above.snapshot is None
    assert [s.name for s in runtime.store.list()] == [below.snapshot]
    # The run names the point that failed it. That point's values were restored.
    assert run.status == "failed" and run.error.message == above.error.message
    assert run.termination_condition == "convergenceCriteriaSatisfied"
    assert not run.iterate_recovered


def check_specs(unit, flow, precipitating):
    state = unit.state
    assert state.precipitating == precipitating
    assert state.solid.value == (flow - 1 if precipitating else 0)
    assert state.flow.fixed and state.flow.value == flow
    assert unit.level.fixed and unit.level.value == 5
    assert state.density.fixed and state.density.value == 42
    assert not unit.demand.fixed


@pytest.mark.component
@pytest.mark.parametrize("flow,precipitating", [(0.5, False), (4, True)])
def test_initialization_switches_the_branch_and_keeps_specs(
    package, flow, precipitating
):
    m = tank(1.5 if not precipitating else 0.5)
    unit = m.fs.tank
    unit.state.choose()
    unit.state.density.fix(42)
    unit.state.flow.fix(flow)
    initialize_flowsheet(m, options={"option": 1})
    check_specs(unit, flow, precipitating)
    # The user's initializer options also apply to the second attempt.
    assert unit.runs == [{"option": 1}] * 2


@pytest.mark.integration
def test_guided_initialization_keeps_the_new_branch(package, runtime):
    m = tank(0.5)
    results = []

    def operation(rt):
        plan = RecoveryPlan(stages=["unit_initialize"])
        results.extend(initialize_units(m, rt, plan)[1])
        return "converged"

    assert runtime.solve(m, operation=operation).status == "converged"
    assert [(r.method, r.status) for r in results] == [("default_initializer", "ok")]
    check_specs(m.fs.tank, 0.5, False)


@pytest.mark.integration
def test_failed_guided_initialization_keeps_no_half_switched_state(package, runtime):
    m = tank(-1)

    def operation(rt):
        plan = RecoveryPlan(stages=["unit_initialize"])
        assert initialize_units(m, rt, plan)[1][0].status == "failed"
        return "failed"

    assert runtime.solve(m, operation=operation).status == "failed"
    assert m.fs.tank.state.precipitating


@pytest.fixture
def session(package, runtime, studio_project_dir):
    (studio_project_dir / "hooks.py").write_text(
        f"from {__name__} import plant as build_model\n"
    )
    flows = [dict(target=f"{f}.state.flow", value=4) for f in ("F1", "F2")]
    document = FlowsheetDocument(
        specs=[*flows, dict(target="F1.state.density", value=42)],
        initialization={"strategy": "default"},
        optimization=dict(
            objective=dict(target="F1.demand"), decisions=["F1.state.density"]
        ),
    )
    save_flowsheet_atomic(studio_project_dir, document)
    return KernelSession(studio_project_dir)


def request(session, method, **params):
    reply = session.handle(
        KernelRequest(type="request", request_id="t", method=method, params=params)
    )
    assert reply.ok, reply.error
    return reply.result


def feed(session, flow, *units):
    ops = [dict(op="set_spec", target=f"{u}.state.flow", value=flow) for u in units]
    request(session, "apply_patch", expected_rev=session.rev, ops=ops)


@pytest.mark.integration
@pytest.mark.parametrize("guided", [False, True])
def test_selected_units_can_be_initialized_alone(session, guided):
    feed(session, 0.5, "F1", "F2")
    if guided:
        plan = dict(units=["F1"], stages=["unit_initialize"])
        params = dict(pipeline="guided", options=dict(studio_recovery=plan))
        assert request(session, "solve", **params)["status"] == "converged"
    else:
        done = request(session, "initialize", targets=["F1"])
        assert done["status"] == "converged", done["error"]
    fs = session.model.fs
    assert not fs.F1.state.precipitating and fs.F2.state.precipitating
    # The unit that was not selected still fails a solve.
    run = request(session, "solve", pipeline="direct")["run"]
    assert run["status"] == "failed" and "fs.F2.state" in run["error"]["message"]
    assert request(session, "initialize")["status"] == "converged"
    assert request(session, "solve", pipeline="direct")["status"] == "converged"


@pytest.mark.integration
@pytest.mark.parametrize("route", ["guided", "auto"])
@pytest.mark.parametrize("flow,solid", [(4, 3), (0.5, 0)])
def test_a_run_in_another_mode_publishes_its_branch(session, route, flow, solid):
    feed(session, 4.5 - flow, "F1")
    request(session, "initialize")
    feed(session, flow, "F1")
    run = request(session, "solve", mode="optimize", pipeline=route)["run"]
    assert run["status"] == "converged", run["error"]
    state = session.model.fs.F1.state
    assert state.precipitating == (solid > 0)
    assert state.solid.value == pytest.approx(solid)
    # Optimization frees this decision. The simulation keeps it specified.
    assert state.density.fixed and state.density.value == 42
    assert session.projection.dof == 0


@pytest.mark.component
def test_other_errors_and_failed_switches_change_nothing(package, monkeypatch):
    unit = tank(-1).fs.tank
    with pytest.raises(ValueError, match="negative flow"):
        run_initializer(Refuses(), unit)
    assert unit.state.precipitating
    assert unit.level.fixed and unit.level.value == 5 and not unit.demand.fixed

    class Broken:
        def initialize(self, unit):
            raise RuntimeError("no license")

    with pytest.raises(RuntimeError, match="no license"):
        run_initializer(Broken(), unit)
    assert unit.level.value == 5
    monkeypatch.setattr(package, "check_saturation_branch", Broken().initialize)
    with pytest.raises(RuntimeError, match="no license"):
        branch_error(unit)
    monkeypatch.delitem(sys.modules, "epcsaft_pse")
    with pytest.raises(RuntimeError, match="no license"):
        run_initializer(Broken(), unit)


@pytest.mark.component
@pytest.mark.parametrize("fails", [False, True])
def test_a_state_outside_the_unit_is_restored(package, fails):
    """An IDAES ideal separator leaves the state of the unit above it fixed."""
    m = tank(0.5)
    upstream, unit = m.fs.tank, SimpleNamespace(model=lambda: m)
    upstream.state.flow.unfix()

    def initialize():
        upstream.state.choose()
        upstream.state.flow.fix()
        if fails:
            raise ValueError("partway")

    unit.initialize = initialize
    initializer = SimpleNamespace(initialize=lambda u: check_saturation_branch(m))
    if fails:
        with pytest.raises(ValueError, match="partway"):
            run_initializer(initializer, unit)
    else:
        run_initializer(initializer, unit)
    assert not upstream.state.flow.fixed
    assert upstream.state.precipitating == fails


@pytest.mark.unit
def test_models_without_the_package_do_not_import_it():
    code = (
        "import sys\n"
        "from pyomo.environ import ConcreteModel\n"
        "from idaes_studio.adapters.conserved import branch_error\n"
        "import idaes_studio.kernel.session\n"
        "assert branch_error(ConcreteModel()) is None\n"
        "assert 'epcsaft_pse' not in sys.modules\n"
    )
    subprocess.run([sys.executable, "-c", code], check=True)


ENGINE_PACKAGE = '''
import sys
sys.path.insert(0, {tests!r})
from carbonation_inputs import carbonation_model
from epcsaft_pse import carbonation_sle
from epcsaft_pse.properties import ConservedEquilibriumParameterData
from idaes.core import declare_process_block_class

@declare_process_block_class("Package")
class PackageData(ConservedEquilibriumParameterData):
    CONFIG = ConservedEquilibriumParameterData.CONFIG(
        carbonation_sle(*carbonation_model(), temperature=343.15)
    )
'''


@pytest.mark.integration
def test_engine_saturation_crossing(studio_project_dir, monkeypatch):
    """Cross saturation both ways and compare with a direct Engine solve."""
    source = os.environ.get("EPCSAFT_PSE_SOURCE")
    if not source:
        pytest.skip("Set EPCSAFT_PSE_SOURCE to an epcsaft-pse source checkout")
    for name in ("epcsaft", "epcsaft_pse"):
        pytest.importorskip(name)
    if importlib.util.find_spec("idaes_studio.databank.epcsaft_store") is None:
        pytest.skip("Studio cannot load or copy Engine models yet (issue 18)")
    tests = str(Path(source) / "tests")
    monkeypatch.syspath_prepend(tests)
    from carbonation_inputs import carbonation_model, reference_solid_mol_kg

    water = 1 / carbonation_model()[0].parameters.molar_masses[0]

    def specs(li):
        flows = {"H2O": water, "Li": li, "Na": 5.3 - li, "Cl": 3, "C": 1.15}
        return [
            dict(op="set_spec", target=f"FEED.outlet.flow_mol_comp[0,{j}]", value=n)
            for j, n in flows.items()
        ]

    models = "idaes.models.unit_models."
    package = {"property_package": {"$ref": "props"}}
    none = {"$ref": models + "separator:EnergySplittingType.none"}
    reactor = {
        **package,
        "phase_outlet_map": {"Liq": "liq_outlet", "Sol": "sol_outlet"},
        "energy_balance_type": {"$ref": "idaes.core:EnergyBalanceType.none"},
        "momentum_balance_type": {"$ref": "idaes.core:MomentumBalanceType.none"},
        "energy_split_basis": none,
        "has_heat_transfer": False,
        "has_pressure_change": False,
    }
    custom = studio_project_dir / "custom" / "conserved.py"
    custom.write_text(ENGINE_PACKAGE.format(tests=tests))
    save_flowsheet_atomic(
        studio_project_dir,
        FlowsheetDocument(
            property_packages={"props": dict(type_id="custom.conserved:Package")},
            units={
                "FEED": dict(type_id=models + "feed:Feed", config=package),
                "REACTOR": dict(type_id=models + "flash:Flash", config=reactor),
                "MOTHER": dict(type_id=models + "product:Product", config=package),
                "CRYSTALS": dict(type_id=models + "product:Product", config=package),
            },
            arcs={
                "s1": dict(source="FEED.outlet", destination="REACTOR.inlet"),
                "s2": dict(source="REACTOR.liq_outlet", destination="MOTHER.inlet"),
                "s3": dict(source="REACTOR.sol_outlet", destination="CRYSTALS.inlet"),
            },
            specs=specs(0.10),
        ),
    )
    session = KernelSession(studio_project_dir)

    def call(method, **params):
        request = KernelRequest(
            type="request", request_id="t", method=method, params=params
        )
        reply = session.handle(request)
        assert reply.ok, reply.error
        return reply.result

    def check(li, solid):
        fs = session.model.fs
        crystals = fs.CRYSTALS.inlet.flow_mol_comp[0, "C"].value
        assert crystals == pytest.approx(solid, rel=1e-6, abs=1e-12)
        for j in ("H2O", "Li", "Na", "Cl", "C"):
            feed = fs.FEED.outlet.flow_mol_comp[0, j]
            products = [
                p.inlet.flow_mol_comp[0, j].value for p in (fs.MOTHER, fs.CRYSTALS)
            ]
            assert feed.fixed and sum(products) == pytest.approx(feed.value, rel=1e-8)
        assert fs.FEED.outlet.flow_mol_comp[0, "Li"].value == li
        assert session.projection.dof == 0

    # The stale branch passes every residual check, but holds no solid.
    present = reference_solid_mol_kg(3, li=1.30, c=1.15)
    assert present > 0.5
    assert session.document.initialization == {}
    for li, solid in ((0.10, 0), (1.30, present), (0.10, 0)):
        call("apply_patch", expected_rev=session.rev, ops=specs(li))
        if li == 1.30:
            run = call("solve", pipeline="direct")["run"]
            assert run["status"] == "failed"
            assert run["termination_condition"] == "convergenceCriteriaSatisfied"
            assert "REACTOR.control_volume.properties_in" in run["error"]["message"]
            check(li, 0)
        elif getattr(session.model, "_studio_solved", False):
            # Downward crossing from the solved precipitating branch: Direct stops
            # at iter 0 on the equilibrium boundary without requiring uses_engine(m),
            # preserves state, and explains why.
            assert session.model.fs.REACTOR.control_volume.properties_in[0.0].precipitating
            before_crystals = session.model.fs.CRYSTALS.inlet.flow_mol_comp[0, "C"].value
            down = call("solve", pipeline="direct", options={"max_iter": 15})["run"]
            assert down["status"] == "failed"
            assert down["termination_condition"] == "error"
            assert down["iterations"] == 0
            assert down["objective"] is None and down["max_residual"] is None
            assert not down["iterate_recovered"]
            assert down["error"] is not None
            assert down["error"]["code"] == "SOLVE_FAILED"
            msg = down["error"]["message"]
            assert "phase boundary" in msg and "absent" in msg
            assert "Initialize" in msg and "Auto" in msg
            assert session.model.fs.REACTOR.control_volume.properties_in[0.0].precipitating
            assert session.model.fs.CRYSTALS.inlet.flow_mol_comp[0, "C"].value == pytest.approx(
                before_crystals
            )
            assert session.model.fs.FEED.outlet.flow_mol_comp[0, "Li"].value == li

            # Explicit Auto with initialization={} reaches reinitialize and recovers zero solid.
            auto = call("solve", pipeline="auto", options={"max_iter": 15})["run"]
            assert auto["status"] == "converged", auto["error"]
            assert auto["error"] is None
            assert "reinitialize" in auto["stages"]
            assert not session.model.fs.REACTOR.control_volume.properties_in[0.0].precipitating
            check(li, 0)

            # Restore precipitating branch to also verify explicit initialize + direct downward.
            call("snapshot_manage", action="restore", name="precipitating")
            call("apply_patch", expected_rev=session.rev, ops=specs(li))
        assert call("initialize", strategy="sequential")["status"] == "converged"
        assert call("solve", pipeline="direct")["status"] == "converged"
        check(li, solid)
        if li == 1.30:
            call("snapshot_manage", action="save", name="precipitating")
            # Unrelated iteration-limit control on the valid precipitating branch.
            call("apply_patch", expected_rev=session.rev, ops=specs(1.20))
            limited = call("solve", pipeline="direct", options={"max_iter": 0})["run"]
            assert limited["status"] == "failed"
            assert limited["termination_condition"] == "iterationLimit"
            assert limited["error"] is None
            call("snapshot_manage", action="restore", name="precipitating")
            call("apply_patch", expected_rev=session.rev, ops=specs(1.30))
            assert call("solve", pipeline="direct")["status"] == "converged"
            check(1.30, present)
    call("snapshot_manage", action="restore", name="precipitating")
    assert call("solve", pipeline="direct")["status"] == "converged"
    check(1.30, present)
