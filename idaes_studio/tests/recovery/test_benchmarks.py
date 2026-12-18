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
"""Cold-start recovery on three independent kernel workspaces."""

import json
import re

import pytest
from pyomo.environ import Var, value

from idaes_studio.contracts.kernel_msgs import KernelRequest
from idaes_studio.examples.catalog import CORE, stage
from idaes_studio.kernel.session import KernelSession
from idaes_studio.recovery.contracts import RecoveryReport
from idaes_studio.recovery.verify import boundary_closure, residuals

pytestmark = pytest.mark.integration


def cold_hda(path):
    stage(next(r for r in CORE if r.id == "hda_membrane"), path)
    # apply_specs(initial=True) invokes custom_scaling at build time, which
    # itself invokes custom_init. Remove both from this temporary project.
    with (path / "hooks.py").open("a") as f:
        f.write("\ndel custom_init, custom_scaling\n")
    return KernelSession(path)


def solve(session, pipeline, plan=None, **opts):
    response = session.handle(
        KernelRequest(
            type="request",
            request_id=pipeline,
            method="solve",
            params=dict(
                pipeline=pipeline, options={"studio_recovery": plan or {}, **opts}
            ),
        )
    )
    assert response.ok, response.error
    return response.result["run"]


def values(m):
    return {v.name: v.value for v in m.component_data_objects(Var)}


def report(session):
    job = session.runtime.job_dir
    return RecoveryReport.model_validate_json(
        (job / "recovery/report.json").read_bytes()
    )


def _benchmark(session, plan, closure, **opts):
    initial = values(session.model)
    naive = solve(session, "direct", **opts)
    naive_scaled = (
        residuals(session.model)[0] if naive["status"] == "converged" else None
    )
    assert naive["status"] != "converged" or naive_scaled >= 1e-8, "benchmark not hard"
    session = KernelSession(session.project_dir)
    assert values(session.model) == initial
    guided = solve(session, "guided", plan, **opts)
    result = report(session)
    v = result.verification
    scale = next(s.scaling for s in result.stages if s.scaling)
    steps = sum(s.homotopy.steps for s in result.stages if s.homotopy)
    print(
        json.dumps(
            dict(
                project=str(session.project_dir),
                naive=naive["status"],
                termination=naive["termination_condition"],
                inf_pr=naive["max_residual"],
                naive_scaled=naive_scaled,
                guided=guided["status"],
                verification=v.model_dump() if v else None,
                steps=steps,
                before=scale.condition_before,
                after=scale.condition_after,
                hazards=sorted({h.code for h in scale.hazards}),
            )
        )
    )
    assert guided["status"] == result.status == "converged", guided
    assert v.passed and v.max_scaled_residual < 1e-8 and v.max_relative_residual < 1e-8
    assert v.max_unscaled_residual is not None and v.bound_violations == 0
    assert v.tight_tol_max_rel_change < 1e-6
    mass, energy = closure(session.model.clone().fs)
    print("closure", mass, energy)
    assert mass < 1e-6 and energy < 1e-6
    job = session.project_dir / result.evidence.job_dir
    size = (job / result.evidence.ipopt_log).stat().st_size
    assert size > 0 and result.evidence.stage_checkpoints
    for path in result.evidence.stage_checkpoints:
        assert (job / path).is_file()
    for s in result.stages:
        assert 0 <= s.log_range[0] <= s.log_range[1] <= size
        assert not re.search(r"fs\.|\w_\w", s.summary)
    session.snapshots.restore(session.model, result.evidence.pre_snapshot)
    assert values(session.model) == initial
    return result, scale, steps


def test_hda_recycle_cold(tmp_path):
    """B1. Cold HDA without either model-specific preparation hook."""

    def closure(f):
        inputs = [f.T_FEED.properties[0], f.M101.H_FEED_state[0]]
        outputs = [u.properties[0] for u in (f.FUEL, f.BENZ, f.TOL_BOT)]
        # Boundary enthalpies are lazy in the HDA package. Evaluate only the
        # newly constructed PR auxiliaries, leaving all solved values intact.
        for state in inputs + outputs:
            old = (
                len(state.pr_definition)
                if state.component("pr_definition") is not None
                else 0
            )
            for phase in state.phase_list:
                state.get_enthalpy_flow_terms(phase)
            for k, c in state.pr_definition.items():
                if k > old:
                    state.pr_domain[k].set_value(value(c.expr.arg(1)))
        return boundary_closure(
            inputs,
            outputs,
            [u.heat_duty[0] for u in (f.H101, f.F101, f.F102, f.MEM101)]
            + [u.work_mechanical[0] for u in (f.C101, f.C102)],
        )

    result, scale, _ = _benchmark(
        cold_hda(tmp_path),
        dict(use_hooks=False, tear_iter_lim=2),
        closure,
        **BOUND_OPTIONS,
    )
    tear = next(s.tear for s in result.stages if s.tear)
    # The heuristic can break both recycle cycles at their shared edge.
    assert set(tear.tear_arcs) & {
        "fs.a02",
        "fs.a03",
        "fs.a04",
        "fs.a05",
        "fs.a06",
        "fs.a07",
    }
    assert any(h.code == "vapor_only_phase_equilibrium" for h in scale.hazards)


def test_btx_illscaled_corner(tmp_path):
    """B2. Omit set_scaling, span six feed decades, and start free variables at the corner."""
    stage(next(r for r in CORE if r.id == "btx_demo"), tmp_path)
    (tmp_path / "hooks.py").write_text(
        """from idaes.models.flowsheets.demo_flowsheet import build_flowsheet, set_dof
from pyomo.environ import Var
def build_model():
    m=build_flowsheet()
    set_dof(m)
    m.fs.M01.inlet_1.flow_mol.fix(1e3)
    m.fs.M01.inlet_2.flow_mol.fix(1e-3)
    for v in m.component_data_objects(Var):
        if not v.fixed and v.value is not None:
            v.set_value(0.99*v.ub if v.ub is not None else 10*v.value,skip_validation=True)
    return m
"""
    )

    def closure(f):
        return boundary_closure(
            [f.M01.inlet_1_state[0], f.M01.inlet_2_state[0]],
            [f.F03.control_volume.properties_out[0]],
            [f.H02.heat_duty[0], f.F03.heat_duty[0]],
        )

    result, scale, _ = _benchmark(
        KernelSession(tmp_path), dict(use_hooks=False), closure, **BOUND_OPTIONS
    )
    assert any(
        s.tear and not s.tear.tear_arcs and s.tear.order == [["M01"], ["H02"], ["F03"]]
        for s in result.stages
    )
    assert scale.condition_after < scale.condition_before
    assert any(h.code == "tiny_reference_value" for h in scale.hazards)


# Preserve trace concentrations and phase fractions when IPOPT starts a polish.
BOUND_OPTIONS = dict(bound_push=1e-10, bound_frac=1e-10, bound_relax_factor=0)


def cstr_model(volume=10):
    from idaes.core import FlowsheetBlock
    from idaes.models.properties.examples.saponification_reactions import (
        SaponificationReactionParameterBlock,
    )
    from idaes.models.properties.examples.saponification_thermo import (
        SaponificationParameterBlock,
    )
    from idaes.models.unit_models import CSTR, Feed, Mixer, Separator
    from idaes.models.unit_models.mixer import MomentumMixingType
    from pyomo.environ import ConcreteModel, TransformationFactory
    from pyomo.network import Arc

    m = ConcreteModel()
    f = m.fs = FlowsheetBlock(dynamic=False)
    p = f.properties = SaponificationParameterBlock()
    f.reactions = SaponificationReactionParameterBlock(property_package=p)
    f.feed = Feed(property_package=p)
    f.mix = Mixer(
        property_package=p,
        inlet_list=["fresh", "recycle"],
        momentum_mixing_type=MomentumMixingType.none,
    )
    f.reactor = CSTR(
        property_package=p,
        reaction_package=f.reactions,
        has_equilibrium_reactions=False,
        has_heat_of_reaction=True,
    )
    f.split = Separator(property_package=p, outlet_list=["purge", "recycle"])
    f.a = Arc(source=f.feed.outlet, destination=f.mix.fresh)
    f.b = Arc(source=f.mix.outlet, destination=f.reactor.inlet)
    f.c = Arc(source=f.reactor.outlet, destination=f.split.inlet)
    f.d = Arc(source=f.split.recycle, destination=f.mix.recycle)
    TransformationFactory("network.expand_arcs").apply_to(m)
    f.feed.flow_vol.fix(1e-3)
    f.feed.temperature.fix(303.15)
    f.feed.pressure.fix(101325)
    for j, x in zip(
        ["H2O", "NaOH", "EthylAcetate", "SodiumAcetate", "Ethanol"],
        [55388, 100, 100, 1e-8, 1e-8],
    ):
        f.feed.conc_mol_comp[0, j].fix(x)
    f.mix.outlet.pressure.fix(101325)
    f.reactor.volume.fix(volume)
    f.split.split_fraction[0, "recycle"].fix(0.95)
    return m


def test_cstr_recycle_stiff(tmp_path):
    """B3. 10 m³ adiabatic reactor, 95% recycle, no tear pass at the target."""
    stage(next(r for r in CORE if r.id == "btx_demo"), tmp_path)
    (tmp_path / "hooks.py").write_text(
        "from idaes_studio.tests.recovery.test_benchmarks import cstr_model as build_model\n"
    )

    def closure(f):
        # This package uses sensible enthalpy and carries reaction heat separately.
        return boundary_closure(
            [f.feed.properties[0]],
            [f.split.purge_state[0]],
            [f.reactor.control_volume.heat_of_reaction[0]],
            molecular_weights={
                "H2O": 0.018015,
                "NaOH": 0.039997,
                "EthylAcetate": 0.088106,
                "SodiumAcetate": 0.082034,
                "Ethanol": 0.046069,
            },
        )

    result, _, steps = _benchmark(
        KernelSession(tmp_path),
        dict(stages=["unit_initialize", "scale", "solve", "homotopy"], tear_iter_lim=3),
        closure,
        **BOUND_OPTIONS,
    )
    assert result.continuation_dependent and steps > 0
    path = next(s.homotopy for s in result.stages if s.homotopy)
    assert path.anchor_source == "recycle_split" and path.progress == 1
    assert path.variables[0].anchor == 0.1 and path.variables[0].target == 0.95
