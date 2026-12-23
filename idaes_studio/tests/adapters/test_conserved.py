"""Solid branches of conserved-equilibrium states.

The stand-in package needs no Engine. Its state holds a solid when flow is above
one, on a row that a solver cannot question. The last test uses the real Engine.
"""

import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
from types import ModuleType, SimpleNamespace

import pytest

pytest.importorskip("idaes")
from pyomo.core.base.block import BlockData, declare_custom_block
from pyomo.environ import Block, ConcreteModel, Constraint, Objective, Var

from idaes.core import FlowsheetBlock, UnitModelBlockData, declare_process_block_class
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


@declare_custom_block("ConservedState")
class ConservedEquilibriumStateData(BlockData):
    def __init__(self, component):
        super().__init__(component)
        self.flow = Var(initialize=2)
        self.solid = Var(initialize=1)
        self.split = Constraint(expr=self.solid == self.flow - 1)

    def define_state_vars(self):
        return {"flow": self.flow}

    def choose(self):
        if self.flow.value > 1:
            self.split.activate()
            self.solid.unfix()
            self.solid.set_value(self.flow.value - 1)
        else:
            self.split.deactivate()
            self.solid.fix(0)


def check_saturation_branch(m):
    for b in m.component_data_objects(Block, active=True):
        if isinstance(b, ConservedEquilibriumStateData):
            if (b.flow.value > 1) != b.split.active:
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
    package = ModuleType("epcsaft_pse")
    package.SaturationBranchError = SaturationBranchError
    package.check_saturation_branch = check_saturation_branch
    properties = ModuleType("epcsaft_pse.properties")
    properties.ConservedEquilibriumStateData = ConservedEquilibriumStateData
    monkeypatch.setitem(sys.modules, "epcsaft_pse", package)
    monkeypatch.setitem(sys.modules, "epcsaft_pse.properties", properties)
    return package


def tank(flow):
    m = ConcreteModel()
    m.fs = FlowsheetBlock(dynamic=False)
    m.fs.tank = Tank()
    m.fs.tank.state.flow.fix(flow)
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

    assert runtime.solve(m, operation=then_infeasible).error is None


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
def test_sweep_saves_no_snapshot_of_a_stale_point(package, runtime):
    m = tank(0.5)
    m.fs.tank.state.choose()
    m.objective = Objective(expr=m.fs.tank.demand)
    run = run_solve_pipeline(
        m,
        runtime,
        mode="optimize",
        sweep=dict(parameter="fs.tank.state.flow", epsilons=[0.7, 4]),
        initialize=False,
        pipeline="direct",
    )
    below, above = run.pareto
    assert (below.status, above.status) == ("converged", "failed")
    assert "index 4" in above.error.message and above.snapshot is None
    assert [s.name for s in runtime.store.list()] == [below.snapshot]


def check_specs(unit, flow, precipitating):
    state = unit.state
    assert state.split.active == precipitating != state.solid.fixed
    assert state.solid.value == (flow - 1 if precipitating else 0)
    assert state.flow.fixed and state.flow.value == flow
    assert unit.level.fixed and unit.level.value == 5
    assert not unit.demand.fixed


@pytest.mark.component
@pytest.mark.parametrize("flow,precipitating", [(0.5, False), (4, True)])
def test_initialization_switches_the_branch_and_keeps_specs(
    package, flow, precipitating
):
    m = tank(1.5 if not precipitating else 0.5)
    unit = m.fs.tank
    unit.state.choose()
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


@pytest.mark.component
def test_other_errors_and_failed_switches_change_nothing(package, monkeypatch):
    unit = tank(-1).fs.tank
    with pytest.raises(ValueError, match="negative flow"):
        run_initializer(Refuses(), unit)
    assert unit.state.split.active and not unit.state.solid.fixed
    assert unit.level.fixed and unit.level.value == 5 and not unit.demand.fixed

    class Broken:
        def initialize(self, unit):
            raise RuntimeError("no license")

    with pytest.raises(RuntimeError, match="no license"):
        run_initializer(Broken(), unit)
    assert unit.level.value == 5
    package.check_saturation_branch = Broken().initialize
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

    def initialize():
        upstream.state.choose()
        upstream.demand.fix()
        if fails:
            raise ValueError("partway")

    unit.initialize = initialize
    initializer = SimpleNamespace(initialize=lambda u: check_saturation_branch(m))
    if fails:
        with pytest.raises(ValueError, match="partway"):
            run_initializer(initializer, unit)
    else:
        run_initializer(initializer, unit)
    assert not upstream.demand.fixed
    assert upstream.state.split.active == fails != upstream.state.solid.fixed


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
    for li, solid in ((0.10, 0), (1.30, present), (0.10, 0)):
        call("apply_patch", expected_rev=session.rev, ops=specs(li))
        if li == 1.30:
            run = call("solve", pipeline="direct")["run"]
            assert run["status"] == "failed"
            assert run["termination_condition"] == "convergenceCriteriaSatisfied"
            assert "REACTOR.control_volume.properties_in" in run["error"]["message"]
            check(li, 0)
        assert call("initialize", strategy="sequential")["status"] == "converged"
        assert call("solve", pipeline="direct")["status"] == "converged"
        check(li, solid)
        if li == 1.30:
            call("snapshot_manage", action="save", name="precipitating")
    call("snapshot_manage", action="restore", name="precipitating")
    assert call("solve", pipeline="direct")["status"] == "converged"
    check(1.30, present)
